import argparse
import datetime as dt
import json
import os
import re
import subprocess
import time
from pathlib import Path

DEFAULT_LOG_PATH = Path(
    os.path.expandvars(r"%USERPROFILE%\AppData\LocalLow\Wizards Of The Coast\MTGA\Player.log")
)
REPO_ROOT = Path(__file__).resolve().parent
WALLET_JSON_PATH = REPO_ROOT / "docs" / "wallet.json"
REPO_URL = "https://github.com/Sensei104/mtga-wallet-tracker.git"

MAX_TAIL_BYTES = 40 * 1024 * 1024  # Ultimi 40 MB: lettura istantanea anche su log enormi
HEAD_BYTES = 2 * 1024 * 1024       # Primi 2 MB: fallback login iniziale

ALLOWED_ACCOUNTS = [
    "Cherubino#46284",
    "Subarashi#13357",
    "RonkeyDLuffy#39505",
    "Piediny_MTG#76661",
    "Nombo#94677",
    "Chocolate_freezer#42921",
    "SussyBaka#79564",
    "PuffoDio#66049",
    "Adulto_Funzionale#81557",
    "Gremlins#85709",
    "Paroxetine#03956",
    "AsdoKun#12055",
    "Azdora#70655",
    "Deeokhan#65004",
    "Eternaldragon#36277",
    "TokaiTeio#97373",
    "Peasant#46528",
    "SchoolPrisoner#44684",
    "GoblinGooner#18664",
    "ArmpitZealot#90503",
]
ALLOWED_MAP = {acc.lower(): acc for acc in ALLOWED_ACCOUNTS}


def log(msg: str) -> None:
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def read_log_fast(log_path: Path) -> tuple[str, str]:
    size = log_path.stat().st_size
    with open(log_path, "rb") as f:
        if size <= MAX_TAIL_BYTES:
            full = f.read().decode("utf-8", errors="replace")
            return full, full
        head = f.read(HEAD_BYTES).decode("utf-8", errors="replace")
        f.seek(size - MAX_TAIL_BYTES)
        tail = f.read().decode("utf-8", errors="replace")
        return head, tail


def extract_account_from_text(text: str) -> str | None:
    login_matches = re.findall(
        r"Logged in successfully\.\s*Display Name:\s*([^\r\n]+)",
        text,
        flags=re.IGNORECASE,
    )
    if login_matches:
        return login_matches[-1].strip()

    auth_matches = re.findall(
        r'authenticateResponse.{0,400}?(?:screenName|displayName)\\?"\s*:\s*\\?"([^"\\\r\n]+)',
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if auth_matches:
        return auth_matches[-1].strip()

    last_pos = -1
    found_allowed = None
    text_lower = text.lower()
    for acc_lower, acc_canon in ALLOWED_MAP.items():
        pos = text_lower.rfind(acc_lower)
        if pos > last_pos:
            last_pos = pos
            found_allowed = acc_canon
    if found_allowed:
        return found_allowed

    return None


def parse_log(log_path: Path, account_fallback: str | None = None) -> dict:
    if not log_path.exists():
        raise FileNotFoundError(f"File di log non trovato: {log_path}")

    head_text, tail_text = read_log_fast(log_path)

    login_iter = list(
        re.finditer(
            r"Logged in successfully\.\s*Display Name:\s*([^\r\n]+)",
            tail_text,
            flags=re.IGNORECASE,
        )
    )

    if login_iter:
        last_login = login_iter[-1]
        account = last_login.group(1).strip()
        start_idx = max(0, last_login.start() - 5000)
        session_text = tail_text[start_idx:]
    else:
        session_text = tail_text
        account = (
            extract_account_from_text(tail_text)
            or extract_account_from_text(head_text)
            or (account_fallback.strip() if account_fallback else None)
        )

        if not account:
            prev_log = log_path.with_name("Player-prev.log")
            if prev_log.exists():
                try:
                    _, prev_tail = read_log_fast(prev_log)
                    prev_acc = extract_account_from_text(prev_tail)
                    if prev_acc and prev_acc.lower() in ALLOWED_MAP:
                        account = prev_acc
                        log(f"Auto-login rilevato: recuperato account '{account}' da Player-prev.log")
                except Exception:
                    pass

    gold = None
    gems = None

    for g_pat in [
        r'\\?"gold\\?"\s*:\s*(\d+)',
        r'\\?"Gold\\?"\s*:\s*(\d+)',
        r'\\?"goldTotal\\?"\s*:\s*(\d+)',
    ]:
        g_matches = re.findall(g_pat, session_text)
        if g_matches:
            gold = int(g_matches[-1])
            break

    for d_pat in [
        r'\\?"gems\\?"\s*:\s*(\d+)',
        r'\\?"Gems\\?"\s*:\s*(\d+)',
        r'\\?"gemsTotal\\?"\s*:\s*(\d+)',
    ]:
        d_matches = re.findall(d_pat, session_text)
        if d_matches:
            gems = int(d_matches[-1])
            break

    return {
        "account": account or "UnknownAccount",
        "gold": gold,
        "gems": gems,
    }


def load_wallet(path: Path) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("last_updated", None)
                data.setdefault("active_account", None)
                data.setdefault("accounts", {})
                return data
        except json.JSONDecodeError:
            pass
    return {"last_updated": None, "active_account": None, "accounts": {}}


def sanitize_accounts(accounts: dict) -> tuple[dict, list[str]]:
    cleaned_temp = {}
    removed = []

    for key, val in accounts.items():
        canon = ALLOWED_MAP.get(key.lower())
        if canon and isinstance(val, dict):
            cleaned_temp[canon] = val
        else:
            removed.append(key)

    ordered = {acc: cleaned_temp[acc] for acc in ALLOWED_ACCOUNTS if acc in cleaned_temp}
    return ordered, removed


def cleanup_stale_git_lock() -> None:
    lock_file = REPO_ROOT / ".git" / "index.lock"
    if lock_file.exists():
        try:
            if time.time() - lock_file.stat().st_mtime > 60:
                lock_file.unlink()
                log("Rimosso .git/index.lock rimasto bloccato.")
        except Exception as e:
            log(f"Avviso: impossibile rimuovere index.lock: {e}")


def run_git(args: list[str]) -> subprocess.CompletedProcess:
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = si

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"

    return subprocess.run(
        ["git", "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=10", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        **kwargs,
    )


def run_git_retry(args: list[str], retries: int = 3, base_delay: float = 2.0) -> subprocess.CompletedProcess:
    last_res = None
    for attempt in range(1, retries + 1):
        last_res = run_git(args)
        if last_res.returncode == 0:
            return last_res
        err = (last_res.stderr or last_res.stdout or "").strip()
        if attempt < retries:
            wait_s = base_delay * attempt
            log(f"Tentativo git {args[0]} {attempt}/{retries} fallito ({err}). Riprovo tra {int(wait_s)}s...")
            time.sleep(wait_s)
    return last_res


def save_wallet(wallet_path: Path, data: dict) -> None:
    wallet_path.parent.mkdir(parents=True, exist_ok=True)
    wallet_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def git_sync_before_update() -> bool:
    cleanup_stale_git_lock()
    fetch_res = run_git_retry(["fetch", REPO_URL, "main"], retries=3, base_delay=2.0)
    if fetch_res.returncode != 0:
        log(f"Avviso: git fetch non riuscito: {fetch_res.stderr.strip()}")
        return False

    if run_git(["merge", "--ff-only", "FETCH_HEAD"]).returncode == 0:
        return True

    local_data = load_wallet(WALLET_JSON_PATH)
    if run_git(["reset", "--hard", "FETCH_HEAD"]).returncode == 0:
        remote_data = load_wallet(WALLET_JSON_PATH)
        for acc, val in local_data.get("accounts", {}).items():
            canon = ALLOWED_MAP.get(acc.lower())
            if not canon or not isinstance(val, dict):
                continue
            rem_val = remote_data["accounts"].get(canon)
            if not rem_val or str(val.get("updated_at", "")) > str(rem_val.get("updated_at", "")):
                remote_data["accounts"][canon] = val
        remote_data["accounts"], _ = sanitize_accounts(remote_data["accounts"])
        save_wallet(WALLET_JSON_PATH, remote_data)
    return True


def git_push_wallet(commit_label: str, fetched_ok: bool) -> None:
    cleanup_stale_git_lock()
    status = run_git(["status", "--porcelain", "docs/wallet.json"])
    if status.stdout.strip():
        add_res = run_git(["add", "docs/wallet.json"])
        if add_res.returncode != 0:
            raise RuntimeError(f"git add fallito: {add_res.stderr.strip()}")

        msg = f"{commit_label} ({dt.datetime.now().strftime('%Y-%m-%d %H:%M')})"
        commit_res = run_git(["commit", "-m", msg])
        if commit_res.returncode != 0:
            raise RuntimeError(f"git commit fallito: {commit_res.stderr.strip()}")
    else:
        ahead = run_git(["rev-list", "--count", "FETCH_HEAD..HEAD"]) if fetched_ok else None
        if not ahead or ahead.returncode != 0 or ahead.stdout.strip() == "0":
            log("Nessuna modifica in docs/wallet.json da inviare.")
            return

    push_res = run_git_retry(["push", REPO_URL, "HEAD:main"], retries=3, base_delay=2.0)
    if push_res.returncode != 0:
        raise RuntimeError(f"git push fallito dopo 3 tentativi: {push_res.stderr.strip()}")

    log("Push completato su GitHub.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggiorna docs/wallet.json da MTGA Player.log e fa push su GitHub.")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH, help="Percorso del file Player.log")
    parser.add_argument("--account-fallback", type=str, default=None, help="Nickname di fallback in auto-login")
    parser.add_argument("--no-push", action="store_true", help="Aggiorna solo il file locale senza eseguire git push")
    args = parser.parse_args()

    parsed = parse_log(args.log, account_fallback=args.account_fallback)
    raw_account = parsed["account"]
    canonical_account = ALLOWED_MAP.get(raw_account.lower())

    log(f"Rilevato -> Account: {raw_account} | Gold: {parsed['gold']} | Gems: {parsed['gems']}")

    fetched_ok = False
    if not args.no_push:
        fetched_ok = git_sync_before_update()

    data = load_wallet(WALLET_JSON_PATH)
    data["accounts"], removed = sanitize_accounts(data.get("accounts", {}))
    if data.get("active_account") and data["active_account"].lower() not in ALLOWED_MAP:
        data["active_account"] = None

    if not canonical_account:
        log(f"Account '{raw_account}' non nella lista dei 20 autorizzati: aggiornamento saldo ignorato.")
        if removed:
            save_wallet(WALLET_JSON_PATH, data)
            if not args.no_push:
                git_push_wallet("Remove unauthorized accounts", fetched_ok)
        return

    if parsed["gold"] is None and parsed["gems"] is None:
        log("Attenzione: nessun valore di Gold o Gems trovato nella sessione corrente del Player.log.")
        return

    existing = data["accounts"].get(canonical_account, {})
    new_gold = parsed["gold"] if parsed["gold"] is not None else existing.get("gold", 0)
    new_gems = parsed["gems"] if parsed["gems"] is not None else existing.get("gems", 0)
    now_iso = dt.datetime.now().astimezone().isoformat(timespec="seconds")

    data["accounts"][canonical_account] = {
        "gold": new_gold,
        "gems": new_gems,
        "updated_at": now_iso,
    }
    data["accounts"], _ = sanitize_accounts(data["accounts"])
    data["active_account"] = canonical_account
    data["last_updated"] = now_iso

    save_wallet(WALLET_JSON_PATH, data)
    log(f"Aggiornato: {WALLET_JSON_PATH}")

    if not args.no_push:
        git_push_wallet(f"Update wallet for {canonical_account}", fetched_ok)


if __name__ == "__main__":
    main()

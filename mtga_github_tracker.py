import argparse
import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

DEFAULT_LOG_PATH = Path(
    os.path.expandvars(r"%USERPROFILE%\AppData\LocalLow\Wizards Of The Coast\MTGA\Player.log")
)
REPO_ROOT = Path(__file__).resolve().parent
WALLET_JSON_PATH = REPO_ROOT / "docs" / "wallet.json"
REPO_URL = "https://github.com/Sensei104/mtga-wallet-tracker.git"

# --- WHITELIST FISSA DEI 20 ACCOUNT AUTORIZZATI ---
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


def parse_log(log_path: Path) -> dict:
    if not log_path.exists():
        raise FileNotFoundError(f"File di log non trovato: {log_path}")

    text = log_path.read_text(encoding="utf-8", errors="replace")

    account = None

    login_matches = re.findall(
        r"Logged in successfully\.\s*Display Name:\s*([^\r\n]+)",
        text,
        flags=re.IGNORECASE,
    )
    if login_matches:
        account = login_matches[-1].strip()

    if not account:
        auth_matches = re.findall(
            r'authenticateResponse.{0,400}?(?:screenName|displayName)\\?"\s*:\s*\\?"([^"\\\r\n]+)',
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if auth_matches:
            account = auth_matches[-1].strip()

    if not account:
        for pattern in [
            r'\\?"(?:screenName|displayName|AccountName)\\?"\s*:\s*\\?"([^"\\\r\n]+#\d+)\\?"',
            r'\\?"(?:screenName|displayName|playerName|AccountName)\\?"\s*:\s*\\?"([^"\\\r\n]+)\\?"',
        ]:
            matches = re.findall(pattern, text, flags=re.IGNORECASE)
            if matches:
                account = matches[0].strip()
                break

    gold = None
    gems = None

    for g_pat in [
        r'\\?"gold\\?"\s*:\s*(\d+)',
        r'\\?"Gold\\?"\s*:\s*(\d+)',
        r'\\?"goldTotal\\?"\s*:\s*(\d+)',
    ]:
        g_matches = re.findall(g_pat, text)
        if g_matches:
            gold = int(g_matches[-1])
            break

    for d_pat in [
        r'\\?"gems\\?"\s*:\s*(\d+)',
        r'\\?"Gems\\?"\s*:\s*(\d+)',
        r'\\?"gemsTotal\\?"\s*:\s*(\d+)',
    ]:
        d_matches = re.findall(d_pat, text)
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


def run_git(args: list[str]) -> subprocess.CompletedProcess:
    """Esegue git completamente nascosto senza aprire finestre CMD su Windows."""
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
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        **kwargs,
    )


def git_sync_before_update() -> None:
    fetch_res = run_git(["fetch", REPO_URL, "main"])
    if fetch_res.returncode != 0:
        print(f"Avviso: git fetch non riuscito: {fetch_res.stderr.strip()}")
        return

    ff_res = run_git(["merge", "--ff-only", "FETCH_HEAD"])
    if ff_res.returncode == 0:
        return

    other_dirty = run_git(["status", "--porcelain", "--", ".", ":(exclude)docs/wallet.json"])
    other_commits = run_git(["diff", "--name-only", "FETCH_HEAD...HEAD", "--", ".", ":(exclude)docs/wallet.json"])
    if other_dirty.stdout.strip() or other_commits.stdout.strip():
        if not other_dirty.stdout.strip():
            rebase_res = run_git(["rebase", "FETCH_HEAD"])
            if rebase_res.returncode != 0:
                run_git(["rebase", "--abort"])
                print("Avviso: rebase automatico non riuscito, salto reset per preservare i file locali.")
        else:
            print("Avviso: modifiche locali su altri file, salto reset automatico.")
        return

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
        WALLET_JSON_PATH.write_text(
            json.dumps(remote_data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


def save_wallet(wallet_path: Path, data: dict) -> None:
    wallet_path.parent.mkdir(parents=True, exist_ok=True)
    wallet_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def git_push_wallet(commit_label: str) -> None:
    status = run_git(["status", "--porcelain", "docs/wallet.json"])
    if not status.stdout.strip():
        print("Nessuna modifica in docs/wallet.json da inviare.")
        return

    add_res = run_git(["add", "docs/wallet.json"])
    if add_res.returncode != 0:
        raise RuntimeError(f"git add fallito: {add_res.stderr.strip()}")

    msg = f"{commit_label} ({dt.datetime.now().strftime('%Y-%m-%d %H:%M')})"
    commit_res = run_git(["commit", "-m", msg])
    if commit_res.returncode != 0:
        raise RuntimeError(f"git commit fallito: {commit_res.stderr.strip()}")

    push_res = run_git(["push", REPO_URL, "HEAD:main"])
    if push_res.returncode != 0:
        raise RuntimeError(f"git push fallito: {push_res.stderr.strip()}")

    print("Push completato su GitHub.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggiorna docs/wallet.json da MTGA Player.log e fa push su GitHub.")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH, help="Percorso del file Player.log")
    parser.add_argument("--no-push", action="store_true", help="Aggiorna solo il file locale senza eseguire git push")
    args = parser.parse_args()

    parsed = parse_log(args.log)
    raw_account = parsed["account"]
    canonical_account = ALLOWED_MAP.get(raw_account.lower())

    print(f"Rilevato -> Account: {raw_account} | Gold: {parsed['gold']} | Gems: {parsed['gems']}")

    if not args.no_push:
        git_sync_before_update()

    data = load_wallet(WALLET_JSON_PATH)
    data["accounts"], removed = sanitize_accounts(data.get("accounts", {}))
    if data.get("active_account") and data["active_account"].lower() not in ALLOWED_MAP:
        data["active_account"] = None

    if not canonical_account:
        print(f"Account '{raw_account}' non nella lista dei 20 autorizzati: aggiornamento saldo ignorato.")
        if removed:
            print(f"Rimossi account non autorizzati da wallet.json: {', '.join(removed)}")
            save_wallet(WALLET_JSON_PATH, data)
            if not args.no_push:
                git_push_wallet("Remove unauthorized accounts")
        return

    if parsed["gold"] is None and parsed["gems"] is None:
        print("Attenzione: non ho trovato valori di Gold o Gems nel log. Verifica che 'Detailed Logs' sia attivo in MTGA.")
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
    print(f"Aggiornato: {WALLET_JSON_PATH}")

    if not args.no_push:
        git_push_wallet(f"Update wallet for {canonical_account}")


if __name__ == "__main__":
    main()

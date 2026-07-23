import os
import struct
import requests
import base58
import nacl.signing
from base64 import b64encode
from datetime import datetime, timezone
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box

load_dotenv()

console = Console()

LAMPORTS  = 1_000_000_000
SOL_ADDR  = os.getenv("MASTER_SOL_ADDRESS")
SOL_KEY   = os.getenv("MASTER_SOL_PRIVATE_KEY")
LTC_ADDR  = os.getenv("MASTER_LTC_ADDRESS")
ETH_ADDR  = os.getenv("MASTER_ETH_ADDRESS")
ADDRESS   = SOL_ADDR   # default for receive/send/history
PRIVKEY   = SOL_KEY
RPC_URL   = "https://api.mainnet-beta.solana.com"

# ── RPC helpers ──────────────────────────────────────────────────────────────

def rpc(method, params=None):
    r = requests.post(RPC_URL, json={
        "jsonrpc": "2.0", "id": 1,
        "method": method,
        "params": params or [],
    }, timeout=15)
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"]["message"])
    return data["result"]

def sol_price():
    r = requests.get(
        "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd",
        timeout=10
    )
    return r.json()["solana"]["usd"]

# ── Compact-u16 (Solana wire format) ─────────────────────────────────────────

def cu16(n):
    out = []
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            b |= 0x80
        out.append(b)
        if not n:
            break
    return bytes(out)

# ── Screens ───────────────────────────────────────────────────────────────────

def get_eth_balance(address):
    r = requests.post(
        "https://ethereum.publicnode.com",
        json={"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance", "params": [address, "latest"]},
        headers={"Content-Type": "application/json"},
        timeout=10,
    )
    hex_val = r.json()["result"]
    return int(hex_val, 16) / 1e18

def get_ltc_balance(address):
    r = requests.get(f"https://api.blockcypher.com/v1/ltc/main/addrs/{address}/balance", timeout=10)
    return r.json().get("balance", 0) / 1e8

def get_all_prices():
    r = requests.get(
        "https://api.coingecko.com/api/v3/simple/price?ids=solana,litecoin,ethereum&vs_currencies=usd",
        timeout=10
    )
    d = r.json()
    return d["solana"]["usd"], d["litecoin"]["usd"], d["ethereum"]["usd"]

def screen_balance():
    console.print()
    with console.status("[cyan]Fetching balances…[/cyan]"):
        sol_bal  = rpc("getBalance", [SOL_ADDR])["value"] / LAMPORTS
        ltc_bal  = get_ltc_balance(LTC_ADDR)
        eth_bal  = get_eth_balance(ETH_ADDR)
        sol_p, ltc_p, eth_p = get_all_prices()

    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold cyan", border_style="dim", pad_edge=False)
    table.add_column("",        width=4,  style="bold cyan")
    table.add_column("Balance", width=16, justify="right")
    table.add_column("USD",     width=11, justify="right", style="green")
    table.add_column("Price",   width=11, justify="right", style="dim")

    table.add_row("SOL", f"{sol_bal:.6f}", f"${sol_bal*sol_p:,.2f}", f"${sol_p:,.2f}")
    table.add_row("LTC", f"{ltc_bal:.6f}", f"${ltc_bal*ltc_p:,.2f}", f"${ltc_p:,.2f}")
    table.add_row("ETH", f"{eth_bal:.6f}", f"${eth_bal*eth_p:,.2f}", f"${eth_p:,.2f}")

    total_usd = sol_bal*sol_p + ltc_bal*ltc_p + eth_bal*eth_p
    console.print(table)
    console.print(f"  [dim]SOL[/dim] {SOL_ADDR}")
    console.print(f"  [dim]LTC[/dim] {LTC_ADDR}")
    console.print(f"  [dim]ETH[/dim] {ETH_ADDR}")
    console.print(f"\n  [bold]Total  [green]${total_usd:,.2f} USD[/green][/bold]\n")

def screen_receive():
    console.print()
    console.print(Panel(
        f"[bold yellow]{ADDRESS}[/bold yellow]\n\n"
        f"[dim]Send SOL to this address to fund the master wallet.[/dim]",
        title="[bold white]Receive[/bold white]",
        border_style="yellow",
        padding=(1, 2),
    ))

def screen_send():
    console.print()
    console.print("[bold]Send SOL[/bold]")
    console.print("[dim]Press Ctrl+C to cancel.[/dim]\n")

    try:
        to = console.input("[cyan]To address :[/cyan] ").strip()
        amt = console.input("[cyan]Amount SOL :[/cyan] ").strip()
    except KeyboardInterrupt:
        console.print("\n[dim]Cancelled.[/dim]")
        return

    try:
        lamports = int(float(amt) * LAMPORTS)
    except ValueError:
        console.print("[red]Invalid amount.[/red]")
        return

    if lamports <= 0:
        console.print("[red]Amount must be greater than 0.[/red]")
        return

    try:
        to_bytes = base58.b58decode(to)
        if len(to_bytes) != 32:
            raise ValueError
    except Exception:
        console.print("[red]Invalid destination address.[/red]")
        return

    with console.status("[cyan]Building & signing transaction…[/cyan]"):
        # Keys
        priv = base58.b58decode(PRIVKEY)   # 64 bytes: seed (32) + pubkey (32)
        from_pub = priv[32:]               # public key
        sys_prog = bytes(32)               # 11111111111111111111111111111111

        # Blockhash
        bh_result = rpc("getLatestBlockhash", [{"commitment": "finalized"}])
        blockhash = base58.b58decode(bh_result["value"]["blockhash"])

        # SystemProgram.Transfer instruction data
        ix_data = struct.pack("<IQ", 2, lamports)

        # Message
        header = bytes([1, 0, 1])          # 1 signer, 0 readonly signed, 1 readonly unsigned
        msg = (
            header
            + cu16(3)                      # 3 accounts
            + from_pub + to_bytes + sys_prog
            + blockhash
            + cu16(1)                      # 1 instruction
            + bytes([2])                   # system program is account index 2
            + cu16(2)                      # 2 account indices
            + bytes([0, 1])                # from=0, to=1
            + cu16(len(ix_data))
            + ix_data
        )

        # Sign
        signing_key = nacl.signing.SigningKey(priv[:32])
        sig = signing_key.sign(msg).signature

        # Encode transaction
        tx = cu16(1) + sig + msg
        tx_b64 = b64encode(tx).decode()

    with console.status("[cyan]Broadcasting…[/cyan]"):
        tx_sig = rpc("sendTransaction", [
            tx_b64,
            {"encoding": "base64", "preflightCommitment": "finalized"}
        ])

    console.print(Panel(
        f"[bold green]Sent {float(amt):.6f} SOL[/bold green]\n\n"
        f"[dim]Tx: {tx_sig}[/dim]",
        title="[bold white]Transaction Sent[/bold white]",
        border_style="bright_green",
        padding=(1, 2),
    ))

def screen_history():
    console.print()
    with console.status("[cyan]Loading transactions…[/cyan]"):
        sigs = rpc("getSignaturesForAddress", [ADDRESS, {"limit": 15}])

    if not sigs:
        console.print("[dim]No transactions found.[/dim]")
        return

    table = Table(
        box=box.SIMPLE_HEAVY,
        show_header=True,
        header_style="bold cyan",
        border_style="dim",
        pad_edge=False,
    )
    table.add_column("Date (UTC)",   style="dim",    width=18)
    table.add_column("Signature",    style="yellow", width=32)
    table.add_column("Status",                       width=8)
    table.add_column("Slot",         style="dim",    width=12, justify="right")

    for s in sigs:
        if s.get("blockTime"):
            ts = datetime.fromtimestamp(s["blockTime"], tz=timezone.utc).strftime("%m/%d %H:%M:%S")
        else:
            ts = "—"
        short = s["signature"][:28] + "…"
        status = "[green]OK[/green]" if not s.get("err") else "[red]FAIL[/red]"
        slot = str(s.get("slot", "—"))
        table.add_row(ts, short, status, slot)

    console.print(table)

# ── Main loop ─────────────────────────────────────────────────────────────────

def main():
    console.clear()
    while True:
        console.print()
        console.rule("[bold cyan]SonarPay  ·  SOL Wallet[/bold cyan]")
        console.print()
        console.print("  [bold cyan]1[/bold cyan]  [white]Check Balance[/white]")
        console.print("  [bold cyan]2[/bold cyan]  [white]Send SOL[/white]")
        console.print("  [bold cyan]3[/bold cyan]  [white]Receive[/white]")
        console.print("  [bold cyan]4[/bold cyan]  [white]Transaction History[/white]")
        console.print("  [bold cyan]5[/bold cyan]  [white]Exit[/white]")
        console.print()

        try:
            choice = console.input("[bold cyan]>[/bold cyan] ").strip()
        except (KeyboardInterrupt, EOFError):
            break

        if choice == "1":
            screen_balance()
        elif choice == "2":
            screen_send()
        elif choice == "3":
            screen_receive()
        elif choice == "4":
            screen_history()
        elif choice == "5":
            break
        else:
            console.print("[red]Enter 1–5.[/red]")

    console.print("\n[dim]Goodbye.[/dim]\n")

if __name__ == "__main__":
    main()

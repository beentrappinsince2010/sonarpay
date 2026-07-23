import os
import requests
from dotenv import load_dotenv

load_dotenv()

ADDRESS = os.getenv("MASTER_SOL_ADDRESS")
LAMPORTS_PER_SOL = 1_000_000_000

def get_sol_balance(address):
    resp = requests.post("https://api.mainnet-beta.solana.com", json={
        "jsonrpc": "2.0", "id": 1,
        "method": "getBalance",
        "params": [address]
    })
    lamports = resp.json()["result"]["value"]
    return lamports / LAMPORTS_PER_SOL

def get_sol_price():
    resp = requests.get("https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd")
    return resp.json()["solana"]["usd"]

sol = get_sol_balance(ADDRESS)
price = get_sol_price()
usd = sol * price

print(f"Address : {ADDRESS}")
print(f"Balance : {sol:.6f} SOL")
print(f"Price   : ${price:,.2f} / SOL")
print(f"Value   : ${usd:,.2f} USD")

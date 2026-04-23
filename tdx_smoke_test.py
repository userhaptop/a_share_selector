from pytdx.hq import TdxHq_API

# 先优先测官方 hosts.py 里带 80 端口的服务器，再测 7709
SERVERS = [
    ("上海电信主站Z80", "180.153.18.172", 80),
    ("北京联通主站Z80", "202.108.253.139", 80),
    ("上海电信主站Z1", "180.153.18.170", 7709),
    ("北京联通主站Z1", "202.108.253.130", 7709),
    ("深圳电信主站Z1", "14.17.75.71", 7709),
]

api = TdxHq_API(heartbeat=True, auto_retry=True, raise_exception=False)

ok = False
for name, ip, port in SERVERS:
    print(f"trying {name} {ip}:{port}")
    try:
        if api.connect(ip, port):
            print(f"CONNECTED -> {name} {ip}:{port}")
            df = api.to_df(api.get_security_quotes([(0, "000001"), (1, "600000")]))
            print(df.head())
            api.disconnect()
            ok = True
            break
    except Exception as e:
        print("FAILED:", repr(e))
        try:
            api.disconnect()
        except Exception:
            pass

if not ok:
    raise SystemExit("No TDX server worked.")

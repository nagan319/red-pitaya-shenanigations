from pyrpl import Pyrpl 
p = Pyrpl(hostname="10.42.0.98", gui=False)
print(f"Connected to: {p.rp.hostname}")

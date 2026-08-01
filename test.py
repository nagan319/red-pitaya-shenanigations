"""
Connectivity + sanity test for the Red Pitaya over PyRPL.

A successful "Pyrpl(...)" connection message is not proof the board is
actually working -- PyRPL can report success while register reads silently
return garbage (this happened with a mismatched FPGA bitstream: register
reads for one module returned 0 instead of raising). This script performs
real round-trips through the FPGA to confirm data is actually flowing:

  1. Register write/read-back: write a distinctive value to a hardware
     register and confirm we read the same value back.
  2. Live ADC acquisition: acquire real samples from both scope input
     channels and confirm they're not degenerate (e.g. all zeros or a
     stuck constant), which would indicate a dead/mock connection.

Run with: pyrpl-venv/bin/python3 test.py
"""

from pyrpl import Pyrpl

p = Pyrpl(config="test_config", hostname="10.42.0.98", gui=False)
print(f"Connected to: {p.rp.parameters['hostname']}")

# 1. Register write/read-back round-trip.
original = p.rp.scope.decimation
test_value = 64 if original != 64 else 8192
p.rp.scope.decimation = test_value
readback = p.rp.scope.decimation
p.rp.scope.decimation = original  # restore
assert readback == test_value, (
    f"Register round-trip failed: wrote {test_value}, read back {readback}"
)
print(f"PASS: register write/read-back ({test_value})")

# 2. Live ADC acquisition on both input channels.
# Uses the raw register read path directly (scope._rawdata_chN) rather than
# the async curve()/curve_async() future API, which needs a running Qt/asyncio
# event loop to resolve and just hangs when called headless (gui=False).
p.rp.scope.input1 = "in1"
p.rp.scope.input2 = "in2"
raw1, raw2 = p.rp.scope._rawdata_ch1, p.rp.scope._rawdata_ch2

for name, raw in (("in1", raw1), ("in2", raw2)):
    volts = raw.astype(float) / 2**13  # 14-bit signed ADC counts -> volts
    assert len(raw) > 0, f"{name}: no samples returned"
    assert raw.std() > 0, f"{name}: samples are a stuck constant (std=0) -- dead channel or mock data"
    print(f"PASS: {name} acquired {len(raw)} samples, mean={volts.mean():.4f} V, std={volts.std():.4f} V")

print("\nAll checks passed -- board is genuinely responding, not just connecting.")

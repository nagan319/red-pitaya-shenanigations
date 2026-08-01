"""
Diagnostic for the flat-zero pid_lock.py readout: isolates whether the
problem is (a) genuinely no signal on IN1, (b) the Sampler module's
register reads being stuck, or (c) PID register writes not taking effect.
"""

import time
from pyrpl import Pyrpl

p = Pyrpl(hostname="10.42.0.98", gui=False, config="pid_lock")
rp = p.rp
pid = rp.pid0

# 1. Cross-check IN1 via the known-good scope raw-register path.
raw1 = rp.scope._rawdata_ch1
print(f"scope._rawdata_ch1: len={len(raw1)} std={raw1.std():.4f} sample={raw1[:10]}")

# 2. Bare repeated sampler reads (bypassing .stats()'s averaging).
sampler = rp.sampler
vals = [sampler.in1 for _ in range(20)]
print(f"sampler.in1 x20 (raw, no averaging): {vals}")

# 3. Confirm PID register writes actually stuck.
pid.input = 'in1'
pid.output_direct = 'out1'
pid.setpoint = 0.5 / 20.0
pid.p = 0.05
pid.i = 20.0
pid.min_voltage = 0.0
pid.max_voltage = 0.8
print(f"pid.input readback:         {pid.input}")
print(f"pid.output_direct readback: {pid.output_direct}")
print(f"pid.setpoint readback:      {pid.setpoint}")
print(f"pid.p readback:             {pid.p}")
print(f"pid.i readback:             {pid.i}")
print(f"pid.min_voltage readback:   {pid.min_voltage}")
print(f"pid.max_voltage readback:   {pid.max_voltage}")

# 4. Watch the integrator: if ival grows over time but out1 stays at 0,
#    the output isn't reaching the DAC even though the PID math is running.
print("\nWatching pid.ival and sampler.out1 for 5s:")
for _ in range(10):
    print(f"  ival={pid.ival:.6f}  sampler.out1={sampler.out1:.6f}")
    time.sleep(0.5)

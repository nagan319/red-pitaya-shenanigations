#!/usr/bin/env python3
"""
HeNe laser amplitude stabilization via AOM using the Red Pitaya PID.

Hardware wiring:
  IN1  ← photodiode monitoring first-order AOM diffraction
  OUT1 → RF amplifier → AOM

The FPGA PID closes the loop at 125 MS/s (8 ns per sample). This script
configures it once, then polls the sampler to compute and log RMS error.

Note: monitoring uses rp.sampler (single-value ADC/DAC readback) rather
than rp.scope. On this board/bitstream the Scope module's registers at
0x40100000 don't respond to reads or writes (trigger never clears), while
Sampler and Pid (both at 0x40300000) work correctly. The PID hardware loop
itself is unaffected by this - only trace-based scope monitoring is.
"""

import time
import datetime
import numpy as np
from pyrpl import Pyrpl

# ── Configuration ─────────────────────────────────────────────────────────────

RP_HOSTNAME = "10.42.0.98"

SETPOINT_V = 0.5 # Target voltage at photodiode

ADC_MODE = "HV" # ADC jumper mode. Options are "LV" and "HV". Use "HV" for photodiodes.
ADC_SCALE = 1.0 if ADC_MODE == "LV" else 20.0

# PID values in Hz
P_GAIN = 0.05
I_GAIN = 20.0   

# Output voltage range 
OUT_MIN_V = 0.0 # RF amp does not take negative values
OUT_MAX_V = 0.8 # RP upper bound is 1.0 V, but we want to avoid clipping so something slightly lower is better. 

# Duration over which the sampler averages each in1/out1 readout.
# Sampler reads one ADC/DAC value per Python-level poll (not FPGA-clocked
# like the scope), so this is limited by host<->RP round-trip time rather
# than 8 ns/sample - a few hundred samples over this window is typical.
SAMPLE_WINDOW_S = 0.05

# Wall clock seconds between status outputs
MONITOR_INTERVAL_S = 0.5
SAVE_PATH = f"lock_monitor_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv"

# Connecting to RP
print("Connecting to Red Pitaya...")
p = Pyrpl(hostname=RP_HOSTNAME, gui=False, config="pid_lock")
rp = p.rp

# RP has built-in PID controllers from pid0 to pid3
# Since we're using in1 and out1, we use pid0. This is just a convention - they can be routed to any ports.
pid = rp.pid0

# Configure the IO of pid0 to match our physical configuration
pid.input = 'in1'
pid.output_direct = 'out1'

# Set the PID lock point to our desired setpoint
pid.setpoint = SETPOINT_V / ADC_SCALE

# Configure P and I values (D is for do not use!)
pid.p = P_GAIN
pid.i = I_GAIN
pid.ival = 0.0 # set integrator value to zero. 
# essentially, i is the amount by which we weigh the integral term, while ival is the current accumulated value that we reset between runs.

# Configure PID controller voltage limits
pid.min_voltage = OUT_MIN_V
pid.max_voltage = OUT_MAX_V

# Output to console
print(f"PID configured:")
print(f"  setpoint = {SETPOINT_V:.3f} V (physical),  {pid.setpoint:.4f} V (PyRPL normalized)")
print(f"  P = {P_GAIN},  I = {I_GAIN} Hz")
print(f"  output range: [{OUT_MIN_V}, {OUT_MAX_V}] V")
print("FPGA PID is running at 125 MS/s.\n")

# Sample in1/out1 directly (see module docstring for why not rp.scope)
sampler = rp.sampler

print(f"Sampling in1/out1 for {SAMPLE_WINDOW_S * 1e3:.0f} ms per status line")
print(f"ADC resolution: 14-bit over ±{ADC_SCALE:.0f} V  →  {2 * ADC_SCALE / 2**14 * 1e6:.1f} µV per LSB\n")

timestamps, rms_errors, mean_voltages, out_voltages = [], [], [], []

header = f"{'t (s)':>8}  {'mean (V)':>10}  {'RMS err (mV)':>14}  {'pk-pk (mV)':>12}  {'out (V)':>9}"
print(header)
print("-" * len(header))
t0 = time.time()

try:
    while True:
        # mean/std/min/max of in1 (normalized ±1 V) over SAMPLE_WINDOW_S
        mean_n, std_n, max_n, min_n = sampler.stats(signal='in1', t=SAMPLE_WINDOW_S)
        mean_out = sampler.out1  # instantaneous DAC value, always ±1 V

        mean = mean_n * ADC_SCALE   # physical V on IN1
        pp   = (max_n - min_n) * ADC_SCALE
        bias = mean - SETPOINT_V                    # offset of mean from setpoint
        noise = std_n * ADC_SCALE                    # dispersion around the mean
        rms  = float(np.sqrt(bias ** 2 + noise ** 2))  # RMS error vs. setpoint
        t = time.time() - t0

        timestamps.append(t)
        rms_errors.append(rms)
        mean_voltages.append(mean)
        out_voltages.append(mean_out)

        print(f"{t:8.2f}  {mean:10.4f}  {rms * 1e3:14.4f}  {pp * 1e3:12.4f}  {mean_out:9.4f}")
        time.sleep(MONITOR_INTERVAL_S)

except KeyboardInterrupt:
    print("\nStopped.")
except Exception as e:
    print(f"\nMonitoring loop failed ({e!r}). Saving data collected so far.")

# ── Save ──────────────────────────────────────────────────────────────────────

data = np.column_stack([timestamps, mean_voltages, rms_errors, out_voltages])
np.savetxt(
    SAVE_PATH, data, delimiter=",",
    header="t_s,mean_V,rms_err_V,out_V", comments=""
)
print(f"Saved {len(timestamps)} records to {SAVE_PATH}")

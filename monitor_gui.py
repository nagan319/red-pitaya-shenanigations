#!/usr/bin/env python3
"""
Live GUI monitor + PID tuner for a Red Pitaya IN/OUT pair -- run this
while pid_lock.py or anything else may already be connected to the board.

A radio selector picks IN1 (paired with OUT1) or IN2 (paired with OUT2).
Both members of the pair are read live via the scope's two channels:
ch1 routed to the selected input, ch2 routed to its paired output. This
is a hardware constraint, not a design choice -- there is only one scope
with two channels, so simultaneously verified live readback of all four
signals (IN1/OUT1/IN2/OUT2) isn't possible; you get one full pair at a
time; switching the selector re-routes both channels immediately.

Both channels are read via rp.scope._rawdata_ch1/_rawdata_ch2 (raw FPGA
scope register reads), NOT rp.sampler -- live debugging showed
rp.sampler.in1/in2/out1/out2 reads a hardcoded 0.0 on this board's
current bitstream, confirmed with a real signal physically present and
independently verified on both a bench scope and the Red Pitaya's own
web Oscilloscope app. The scope's input-mux (rp.scope.input1/input2,
used here to route ch2 to out1/out2) was *also* found broken earlier in
this board's debugging session -- writes appeared to succeed but the
physical channel never actually changed. That, like the flat-zero-IN1
bug below, turned out to be a symptom of an underlying corruption that a
full FPGA reflash plus a physical power cycle (a soft reboot alone
wasn't enough) eventually cleared; the mux now works, confirmed directly
by reading OUT1 while a PID loop was actively driving it to a known
setpoint and seeing the readback track it.

Getting a live *value* out of rp.scope._rawdata_chN also requires
explicitly calling rp.scope._start_acquisition() and waiting out one
acquisition's duration (data_length*decimation/125e6 seconds) before
each read -- both channels share one trigger, so this only needs to
happen once per poll, not once per channel. Earlier in this board's
debugging session it appeared safe to just read _rawdata_chN repeatedly
with no re-arming at all and still get live data; after the reflash and
power cycle above, that stopped being true and every channel read back a
constant 0 regardless of the real signal, even while it was being
actively changed. The free-running behavior was itself a symptom of the
same corruption fixed by the reflash/power-cycle, not correct scope
behavior -- a properly-behaved board only refreshes the buffer when
explicitly re-armed, so that's what this script does every poll now.

"RMS" is the rolling standard deviation of the selected input's
mean-value trace over the trailing window (not the standard deviation
*within* one acquisition buffer -- that would measure instantaneous
ripple, not "how much has this signal been drifting lately"). A second
radio selector picks the window length: "short: PID calibration" (25ms,
effectively un-averaged -- shows real transient/ringing while tuning
gains) or "long: steady-state evaluation" (2.5s -- shows residual drift
once locked).

Y-axis autoscaling looks only at the last ~2s of each buffer, not the
full displayed history, so a transient still visible near the left edge
doesn't keep the axis stretched wide and flatten current jitter out of
view.

PID panel: P/I fields (D is a text field for symmetry but is a no-op --
this PyRPL build's Pid class has the D register commented out upstream,
same as pid_lock.py's own "D is for do not use!" note) plus "Engage PID"
(arms rp.pid0 on the selected pair: input=inN, output_direct=outN,
setpoint = the input's current reading, output clamped to
[--out-min-voltage, --out-max-voltage]) and "Apply Gains" (pushes the P/I
fields to the already-armed loop without resetting the lock). Both
actions drive REAL DAC output voltage the moment you click Engage --
treat it like you would pid_lock.py.

"Start Auto-tune" runs a twiddle (coordinate-ascent hill-climbing) search
over P and I instead of a manual grid: from the current gains, it tries
+step on one parameter, keeps the change if the measured cost (stddev of
the selected input over a short post-change window) improved, otherwise
tries -step, otherwise reverts and shrinks that parameter's step size --
then moves to the next parameter. Step sizes grow 1.1x on a win and
shrink 0.9x on two losses, so it self-adapts instead of needing a fixed
grid resolution. Each trial writes the new gains (and resets pid.ival to
0 so a previous trial's residual integrator state doesn't bias the next
one's measurement), waits --twiddle-settle seconds for the transient to
die out, then averages --twiddle-measure seconds of live samples into
one cost number -- both async, spread across normal animation frames
rather than blocking sleeps, so the plots keep updating live throughout
a run. It stops when the total step size shrinks under 1% of where it
started (converged) or --twiddle-max-sweeps is reached (one sweep = one
attempt at both P and I), and always leaves the loop at whatever the
best gains found so far were, whether it converges, hits the sweep cap,
or is stopped manually mid-run by clicking the button again. Trial
history (last few accept/reject decisions) prints in the small status
box under the button so you don't have to watch the live traces by eye
to know whether it's working. Proposed gains are clamped to
[-p-max, +p-max] / [-i-max, +i-max] -- symmetric, not [0, max], because
an inverting actuator needs a NEGATIVE gain to be corrective (measured
directly on this board: forcing OUT1 up moved IN1 down), and there's no
way to know a given setup's polarity in advance, so twiddle has to be
free to walk into negative territory as readily as positive. Since the
actual DAC output is separately clamped to
[--out-min-voltage, --out-max-voltage] regardless of gain,
a runaway proposal can misbehave (oscillate) but can't drive the output
outside the range you already consider safe for manual tuning. Like
Engage/Apply, starting or stopping a run snapshots the current sweep as
a ghost first, so the plot brackets the whole search for an at-a-glance
before/after. If the PID isn't engaged yet when you click Start, it's
engaged first (same as clicking Engage PID) using whatever's currently
in the P/I fields as the starting point. While a run is active, the
Engage/Apply/channel controls are disabled (clicks are ignored) since
they'd otherwise fight the search over the same registers.

A 4th plot below the strip-chart panels shows whether tuning is actually
converging, without having to eyeball jittery live traces. While a run
is active it's ALSO a fixed-window strip-chart, same mechanism as the
three panels above it, just laid out by sweep number (x-axis fixed at
[0, --twiddle-max-sweeps]) instead of elapsed time: ONE point per
completed sweep (not per trial -- a sweep tries both P and I, each
possibly needing a plus AND a minus attempt, so plotting every trial at
its sweep's x stacked several points on top of each other), gray for
that sweep's last raw measurement and purple for the running average of
EVERY trial measured so far this lap (baseline plus every plus/minus
attempt, accepted or not) -- deliberately a running average rather than
a running best/minimum: best-so-far is monotonic by construction and can
get anchored on one lucky low-noise measurement early in a run, making a
search that's actually stalled still look like it's winning, whereas the
average reflects what's actually been measured, so a flat or rising
purple line is an honest "this isn't helping" signal. If a single run's
sweep count would
outgrow that window, or when a NEW auto-tune run starts, the
just-completed lap freezes as a faded ghost on the same x-range while
the next lap draws live on top -- so starting another Auto-tune run
after tweaking something lets you compare this run's convergence
against the previous one's, the same way Engage/Apply let you compare
sweeps on the panels above. The rest of the time -- including right
after a run stops, before the next one begins -- the panel is repurposed
to show a zoomed-in trailing window of the last 25 poll cycles' RMS for
the selected channel instead (ghost hidden meanwhile, since the axis no
longer means the same thing), since the ghost/live sweep view above is
too zoomed-out to answer "how jittery is it *right now*" at a glance.

The input/RMS/output panels display as a fixed-width sweep, like a
strip-chart recorder, not a scrolling window: the x-axis is always
[0, --sweep-window] seconds, and once a sweep fills that box, it freezes
in place as a faded "ghost" (drawn on that SAME x-range, not shifted
anywhere) while a fresh live sweep starts drawing at x=0 on top of it --
so the previous sweep stays visible underneath the new one at matching
scale the whole time, instead of scrolling off-screen. Clicking Engage or
Apply also triggers this reset immediately (in addition to it happening
automatically every --sweep-window seconds), so you get a clean sweep
boundary right when you change a gain, letting you compare before/after
by eye. Switching the IN1/IN2 selector clears history outright (no ghost)
rather than plotting one channel's data next to the other's, since
they're unrelated signals.

The RMS panel also shows a numerical ghost-vs-live comparison (top
right): the average RMS of the just-completed sweep vs. the running
average of the current sweep, plus the percent difference between them
(green/negative = current sweep is quieter, red/positive = worse) --
this is the direct answer to "is the PID actually helping", since eyeing
two jittery lines against each other is unreliable but comparing two
sweep-average numbers isn't.

The pid.* register writes triggered by Engage/Apply go through the SAME
single `rp` connection the scope polling uses, run synchronously on the
main thread (not threaded, not on a second connection). That's the
result of ruling out two fancier designs during live debugging, in order:
  1. First attempt read pid.* back to show status. Individual registers
     (pid.i, pid.max_voltage) hang indefinitely on read on this board,
     even though writing the exact same attributes is instant -- fixed
     by never reading pid.* back at all; track what was written in
     pid_cache instead.
  2. Second attempt moved the writes to a background thread to survive a
     hang without freezing the GUI. But PyRPL's MonitorClient has no
     thread lock, so racing it against the main thread's concurrent
     scope polling corrupted state instead -- this surfaced first as a
     Qt crash ("QObject::startTimer: Timers can only be used with
     threads started with QThread") when the connection was opened
     lazily on the background thread, and even after fixing that by
     connecting eagerly on the main thread, a *second* connection
     (its own port/monitor_server, meant to keep it off the main
     connection entirely) turned out to cause its own problem: running
     two concurrent monitor_server processes against the same board
     produces bus contention that hangs the *other* connection's reads
     -- confirmed directly: 10/10 scope reads succeed with just the main
     connection open, but hang as soon as a second connection is also
     open, even though neither connection is doing anything else at the
     time.
So: one connection, synchronous, write-only. This can't fully protect
against a write itself hanging (rare in testing -- writes have been
consistently instant, ~0.001s, across every register on this board this
session, unlike reads), but it avoids both failure modes above. If a
write ever does hang, the whole GUI will freeze (no thread to isolate it
this time), and the fix is to restart the script.

This board's register-read flakiness itself was a real, separate problem
during debugging -- neither a soft reboot nor a full FPGA reflash alone
fully eliminated it; only after both a reflash AND a physical power
cycle did register reads and the scope's mux/re-arm behavior become
reliable. If things go flaky again, that combination (not just a reboot)
is the thing to try.

Connects with the full pyrpl.Pyrpl(...) wrapper (not the bare
pyrpl.redpitaya.RedPitaya class this script used earlier), using a
freshly-generated, never-reused config file that sets `modules: []`.
Both parts of that matter, found by direct debugging:
  - `modules: []` is needed because Pyrpl(...) by default also builds the
    NetworkAnalyzer software module, whose setup() reads a "minbw"
    hardware register that intermittently reads back 0 on this board,
    causing a ZeroDivisionError on connect. Passing `modules=[]` as a
    kwarg does NOT work -- Pyrpl(...) kwargs are written to the
    *redpitaya* branch of the config, not the *pyrpl* branch, so it has
    to be pre-written into the config file itself before connecting.
  - The *full* Pyrpl wrapper turned out to be required, not optional:
    setting pid.input (or any DSP-routed attribute) validates against
    `module.pyrpl`, a property that walks parent.parent... until it
    finds a real Pyrpl instance. Bare RedPitaya has no such instance in
    its object graph (its own .parent is itself), so that walk never
    terminates -- an actual infinite loop, not a hardware hang, and the
    reason "Engage PID" froze even after every hardware-flakiness fix
    (isolated connection, background thread, single-connection rewrite)
    still failed to help. This was the real bug the whole time.
  - The config name includes the PID so it's never reused -- pyrpl saves
    module state back into the config file continuously, and reusing a
    fixed name would risk auto-restoring a previous session's pid0
    input/output_direct/p/i on connect and silently re-arming the loop
    before you ever click anything. A fresh name each run means Engage
    always starts from a clean, explicit, disengaged state.
reloadfpga is forced off so this never reflashes the FPGA (which would
glitch/reset a concurrently running PID loop), and port/monitor_server_name
are kept distinct from PyRPL's defaults so connecting this script doesn't
kill/restart a monitor_server another script (e.g. pid_lock.py) may
already be using.

Run with (from repo root):

    pyrpl-venv/bin/python3 monitor_gui.py

Optional flags: --hostname, --port, --sweep-window, --interval,
--decimation, --adc1-scale, --adc2-scale, --p-init, --i-init,
--out-min-voltage, --out-max-voltage, --p-max, --i-max, --twiddle-settle,
--twiddle-measure, --twiddle-max-sweeps. Run with --help for details.
"""

import argparse
import os
import time
from collections import deque

import numpy as np
import matplotlib
matplotlib.use("Qt5Agg")
import matplotlib.pyplot as plt
import matplotlib.animation as animation
from matplotlib.widgets import RadioButtons, TextBox, Button

from pyrpl import Pyrpl


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", default="10.42.0.98", help="Red Pitaya IP address")
    parser.add_argument("--port", type=int, default=2223, help="Monitor server port (kept distinct from PyRPL's default 2222 so this runs alongside another connection)")
    parser.add_argument("--server-name", default="monitor_server_gui", help="Monitor server binary/process name on the board (kept distinct so this doesn't kill another script's server)")
    parser.add_argument("--sweep-window", type=float, default=20.0, help="Seconds per sweep: the x-axis is fixed at [0, this], and each time it fills, the just-completed sweep freezes as a faded ghost while a new one draws on top -- like a strip-chart recorder, not a scrolling window")
    parser.add_argument("--interval", type=float, default=20, help="Poll interval in milliseconds")
    parser.add_argument("--decimation", type=int, default=64, help="Scope decimation (8ns * decimation per sample; 64 = 1.9 MS/s, ~8ms per acquisition buffer)")
    parser.add_argument("--adc1-scale", type=float, default=20.0, help="V per normalized unit for IN1 (20.0=HV jumper, 1.0=LV jumper)")
    parser.add_argument("--adc2-scale", type=float, default=20.0, help="V per normalized unit for IN2 (20.0=HV jumper, 1.0=LV jumper)")
    parser.add_argument("--p-init", type=float, default=0.05, help="Initial P gain shown in the PID panel")
    parser.add_argument("--i-init", type=float, default=20.0, help="Initial I gain (Hz, unity-gain frequency) shown in the PID panel")
    parser.add_argument("--out-min-voltage", type=float, default=0.0, help="PID output clamp minimum (V)")
    parser.add_argument("--out-max-voltage", type=float, default=0.8, help="PID output clamp maximum (V) -- matches the ~0.8V practical DAC ceiling noted in CLAUDE.md")
    parser.add_argument("--p-max", type=float, default=50.0, help="Symmetric clamp on P gain during auto-tune -- twiddle never proposes outside [-p-max, +p-max] (an inverting actuator needs negative gain to be corrective, so this isn't a [0, max] clamp)")
    parser.add_argument("--i-max", type=float, default=2000.0, help="Symmetric clamp on I gain (Hz) during auto-tune -- [-i-max, +i-max]")
    parser.add_argument("--twiddle-settle", type=float, default=0.4, help="Seconds auto-tune waits after changing gains, before it starts measuring (let the transient die out)")
    parser.add_argument("--twiddle-measure", type=float, default=0.6, help="Seconds of live samples auto-tune averages into one cost measurement per trial")
    parser.add_argument("--twiddle-max-sweeps", type=int, default=25, help="Hard cap on auto-tune sweeps (one sweep = try both P and I) regardless of convergence")
    return parser.parse_args()


def main():
    args = parse_args()

    # A fresh, uniquely-named config file every run (never reused), holding
    # only `modules: []` -- this is what lets us use the full Pyrpl class
    # (see docstring for why bare RedPitaya doesn't work) without also
    # building NetworkAnalyzer/Lockbox/etc, one of which crashes with a
    # ZeroDivisionError on this board's bitstream. Using a fresh name each
    # run means no PID state (input/output_direct/p/i) from a previous
    # session can ever get auto-restored and silently re-armed on connect
    # -- Engage always starts from a clean, explicit, disengaged state.
    config_dir = os.path.expanduser("~/pyrpl_user_dir/config")
    os.makedirs(config_dir, exist_ok=True)
    config_name = f"monitor_gui_{os.getpid()}"
    with open(os.path.join(config_dir, config_name + ".yml"), "w") as f:
        f.write("pyrpl:\n  gui: false\n  modules: []\n")

    print(f"Connecting to Red Pitaya at {args.hostname} (own monitor server on port {args.port})...")
    p = Pyrpl(
        config=config_name,
        hostname=args.hostname,
        gui=False,
        reloadfpga=False,
        reloadserver=False,
        port=args.port,
        monitor_server_name=args.server_name,
    )
    rp = p.rp
    rp.scope.decimation = args.decimation
    pid = rp.pid0
    # One acquisition takes data_length*decimation/125e6 seconds; wait this
    # long (with margin) after re-arming before trusting the buffer is
    # fresh. See docstring for why re-arming is needed at all now.
    acquisition_s = rp.scope.data_length * args.decimation / 125e6
    rearm_wait_s = acquisition_s * 1.25
    print(f"Connected. scope.decimation={rp.scope.decimation}. Close the plot window or Ctrl+C to stop.")
    print("NOTE: clicking 'Engage PID' drives real DAC output voltage immediately.")

    pairs = {
        "IN1": {"in": "in1", "out": "out1", "scale": args.adc1_scale, "color": "tab:blue"},
        "IN2": {"in": "in2", "out": "out2", "scale": args.adc2_scale, "color": "tab:orange"},
    }

    rms_presets = {
        "short: PID calibration": 0.025,
        "long: steady-state evaluation": 2.5,
    }
    rms_state = {"window_s": rms_presets["short: PID calibration"]}

    maxlen = int(max(args.sweep_window * 1000 / args.interval, 100) * 2)
    t_buf = deque(maxlen=maxlen)
    sel_mean_buf = deque(maxlen=maxlen)
    sel_rms_buf = deque(maxlen=maxlen)
    out_mean_buf = deque(maxlen=maxlen)

    selected = {"ch": "IN1"}
    t0 = time.time()
    t_apply0 = {"t": 0.0}
    pid_state = {"engaged": False, "channel": None}
    # Cache of what we last WROTE to pid0 -- never read pid.* back after
    # writing (see on_engage_toggle for why: some registers hang on read).
    pid_cache = {"p": 0.0, "i": 0.0, "setpoint": 0.0}
    # Numerical ghost-vs-live RMS comparison -- ghost_rms_mean is the
    # average of the just-completed sweep's RMS trace, set whenever a
    # sweep is archived; compared each frame against the current sweep's
    # average-so-far to show a live "is this actually better" number.
    comparison = {"ghost_rms_mean": None}

    # Twiddle (coordinate-ascent) auto-tuner state -- see docstring. Steps
    # get a nonzero floor so tuning still works starting from p=0 or i=0.
    twiddle = {
        "active": False,
        "best_params": [args.p_init, args.i_init],
        "steps": [max(abs(args.p_init), 0.01) * 0.5, max(abs(args.i_init), 0.5) * 0.5],
        "step0_sum": 0.0,
        "names": ["P", "I"],
        "best_cost": None,
        "idx": 0,
        "stage": "baseline",  # baseline -> plus -> minus -> (advance to next idx)
        "sweeps": 0,
        "wait_until": None,
        "measure_until": None,
        "measure_samples": [],
        "log": [],
        # One point per completed sweep for the CURRENT lap of the 4th
        # panel's strip-chart (index 0 = baseline, index N = end of sweep
        # N) -- NOT one point per trial, since a sweep has 2-4 trials
        # (P then I, each possibly needing a plus AND a minus attempt) and
        # plotting every trial at the sweep's x stacked several points on
        # top of each other. sweep_costs is that sweep's last raw
        # measurement (noisy); sweep_avg is the running average of EVERY
        # trial's cost measured so far this lap (not just one per sweep --
        # see cost_sum/cost_n below), sampled at each sweep boundary for
        # plotting. Deliberately NOT a running best/minimum: a best-so-far
        # line is monotonic by construction and can get anchored on one
        # lucky low-noise measurement early on, making a stalled search
        # look like it's still winning -- the average instead reflects
        # what's actually been measured, so a genuinely flat/rising
        # average is an honest "this isn't helping" signal.
        "sweep_costs": [],
        "sweep_avg": [],
        # Running sum/count behind sweep_avg, covering every trial
        # measured this lap (baseline + every plus/minus attempt, whether
        # accepted or not) -- reset alongside sweep_costs each lap.
        "cost_sum": 0.0,
        "cost_n": 0,
        # sweep_origin: value of "sweeps" when the current lap started, so
        # a mid-run lap can tell how far into the current lap it is; the
        # x-axis for sweep_costs/sweep_avg is just their list index (0.. ),
        # which is already lap-relative since twiddle_snapshot_trend clears
        # them at the start of each lap.
        "sweep_origin": 0,
        # Ghost of the previous lap (faded), stored separately from the
        # live Line2D artists so it survives the panel being repurposed
        # for the idle last-N-cycles RMS view between tuning runs.
        "ghost_sweeps": [],
        "ghost_costs": [],
        "ghost_avg": [],
    }

    fig = plt.figure(figsize=(11, 13.5))
    fig.canvas.manager.set_window_title("Red Pitaya IO Monitor")
    gs = fig.add_gridspec(4, 1, left=0.22, right=0.97, top=0.95, bottom=0.045, hspace=0.55)
    ax_sel = fig.add_subplot(gs[0])
    ax_rms = fig.add_subplot(gs[1], sharex=ax_sel)
    ax_out = fig.add_subplot(gs[2], sharex=ax_sel)
    # Not sharex'd with the above -- its x-axis is trial number (while
    # tuning) or "cycles ago" (while idle), not seconds within a sweep.
    ax_trend = fig.add_subplot(gs[3])

    (line_sel_ghost,) = ax_sel.plot([], [], color="tab:blue", lw=1.2, alpha=0.35)
    (line_sel,) = ax_sel.plot([], [], color="tab:blue", lw=1.2)
    ax_sel.grid(True, alpha=0.3)
    ax_sel.axvline(0, color="0.5", lw=0.8, ls="--")

    (line_rms_ghost,) = ax_rms.plot([], [], color="tab:blue", lw=1.0, alpha=0.35)
    (line_rms,) = ax_rms.plot([], [], color="tab:blue", lw=1.0)
    ax_rms.grid(True, alpha=0.3)
    ax_rms.axvline(0, color="0.5", lw=0.8, ls="--")
    rms_compare_text = ax_rms.text(
        0.99, 0.95, "", transform=ax_rms.transAxes, ha="right", va="top",
        fontsize=9, family="monospace",
    )

    (line_out_ghost,) = ax_out.plot([], [], color="tab:green", lw=1.2, alpha=0.35)
    (line_out,) = ax_out.plot([], [], color="tab:green", lw=1.2)
    ax_out.grid(True, alpha=0.3)
    ax_out.axvline(0, color="0.5", lw=0.8, ls="--")
    ax_out.set_xlabel("Time within current sweep (s) -- wraps every --sweep-window seconds")

    # 4th panel: while auto-tune is running, shows the trial-by-trial cost
    # history for THIS run (raw measurement + running best-so-far); the
    # rest of the time it shows a zoomed-in trailing window of the last 25
    # poll cycles' RMS, since the ghost/live sweep view above is too
    # zoomed-out to answer "how jittery is it *right now*" at a glance.
    (line_trend_ghost_raw,) = ax_trend.plot([], [], color="0.4", lw=1.0, alpha=0.25, marker=".", markersize=4)
    (line_trend_ghost_best,) = ax_trend.plot([], [], color="tab:purple", lw=1.6, alpha=0.3)
    (line_trend_raw,) = ax_trend.plot([], [], color="0.4", lw=1.0, alpha=0.6, marker=".", markersize=4)
    (line_trend_best,) = ax_trend.plot([], [], color="tab:purple", lw=1.6)
    ax_trend.grid(True, alpha=0.3)

    # -- Channel selector --------------------------------------------------
    rax = fig.add_axes([0.005, 0.86, 0.11, 0.09])
    rax.set_title("Channel", fontsize=9, fontweight="bold")
    radio = RadioButtons(rax, list(pairs.keys()))

    def route_scope(ch):
        pair = pairs[ch]
        rp.scope.input1 = pair["in"]
        rp.scope.input2 = pair["out"]

    def on_select(label):
        if twiddle["active"]:
            return
        selected["ch"] = label
        pair = pairs[label]
        route_scope(label)
        ax_sel.set_ylabel(f"{label} (V)")
        ax_rms.set_ylabel(f"{label} RMS (V)")
        ax_out.set_ylabel(f"{pair['out'].upper()} (V)")
        for line in (line_sel, line_sel_ghost):
            line.set_color(pair["color"])
        for line in (line_rms, line_rms_ghost):
            line.set_color(pair["color"])
        # Channel switch invalidates all buffered history (it belongs to
        # the other pair's signals) -- clear outright, no ghost, since
        # comparing IN1 against IN2 on one axis isn't meaningful.
        t_buf.clear()
        sel_mean_buf.clear()
        sel_rms_buf.clear()
        out_mean_buf.clear()
        line_sel_ghost.set_data([], [])
        line_rms_ghost.set_data([], [])
        line_out_ghost.set_data([], [])
        comparison["ghost_rms_mean"] = None
        rms_compare_text.set_text("")
        t_apply0["t"] = time.time() - t0
        fig.canvas.draw_idle()

    radio.on_clicked(on_select)

    # -- RMS window selector -------------------------------------------------
    rax_rms = fig.add_axes([0.005, 0.63, 0.14, 0.12])
    rax_rms.set_title("RMS window", fontsize=9, fontweight="bold")
    radio_rms = RadioButtons(rax_rms, list(rms_presets.keys()))

    def on_rms_select(label):
        rms_state["window_s"] = rms_presets[label]

    radio_rms.on_clicked(on_rms_select)
    on_rms_select(list(rms_presets.keys())[0])

    # -- PID control panel -----------------------------------------------
    fig.text(0.01, 0.585, "PID Control", fontsize=9, fontweight="bold")

    ax_engage = fig.add_axes([0.01, 0.53, 0.13, 0.04])
    btn_engage = Button(ax_engage, "Engage PID")

    ax_p = fig.add_axes([0.06, 0.475, 0.08, 0.035])
    box_p = TextBox(ax_p, "P: ", initial=str(args.p_init))

    ax_i = fig.add_axes([0.06, 0.43, 0.08, 0.035])
    box_i = TextBox(ax_i, "I: ", initial=str(args.i_init))

    ax_d = fig.add_axes([0.06, 0.385, 0.08, 0.035])
    ax_d.set_facecolor("0.9")
    box_d = TextBox(ax_d, "D: ", initial="0.0")

    ax_apply = fig.add_axes([0.01, 0.33, 0.13, 0.04])
    btn_apply = Button(ax_apply, "Apply Gains")

    pid_status_text = fig.text(
        0.01, 0.29, "", fontsize=7.5, va="top", family="monospace",
    )

    def _parse_float(text, fallback):
        try:
            return float(text)
        except ValueError:
            return fallback

    def clamp(x, lo, hi):
        return max(lo, min(hi, x))

    def update_pid_status():
        state = "ENGAGED" if pid_state["engaged"] else "disengaged"
        ch_str = pid_state["channel"] or "-"
        pid_status_text.set_text(
            f"PID: {state} (ch={ch_str})\n"
            f"p={pid_cache['p']:.4g}   i={pid_cache['i']:.4g} Hz\n"
            f"setpoint={pid_cache['setpoint']:.4f} (native)\n"
            f"out limits=[{args.out_min_voltage:.2f},\n"
            f"            {args.out_max_voltage:.2f}] V\n"
            f"D field: ignored -- not supported\n"
            f"by this board's PyRPL build"
        )

    def do_snapshot_and_reset():
        """Freeze the just-completed sweep as a faded ghost (drawn on the
        SAME fixed [0, sweep_window] x-axis, not shifted), then start a
        fresh sweep at x=0 -- strip-chart style, not a scrolling window."""
        if not t_buf:
            return
        t_click = t_buf[-1]
        origin = t_apply0["t"]  # start of the sweep that's ending now
        gt, gsel, grms, gout = [], [], [], []
        for ti, mv, rv, ov in zip(t_buf, sel_mean_buf, sel_rms_buf, out_mean_buf):
            if ti >= origin:
                gt.append(ti - origin)
                gsel.append(mv)
                grms.append(rv)
                gout.append(ov)
        line_sel_ghost.set_data(gt, gsel)
        line_rms_ghost.set_data(gt, grms)
        line_out_ghost.set_data(gt, gout)
        comparison["ghost_rms_mean"] = float(np.mean(grms)) if grms else None
        t_apply0["t"] = t_click

    def on_engage_toggle(event):
        if twiddle["active"]:
            return
        ch = selected["ch"]
        pair = pairs[ch]
        if not pid_state["engaged"]:
            current_native = (sel_mean_buf[-1] / pair["scale"]) if sel_mean_buf else 0.0
            p_val = _parse_float(box_p.text, 0.0)
            i_val = _parse_float(box_i.text, 0.0)

            do_snapshot_and_reset()

            # Write-only: never read a pid.* attribute back afterwards
            # (individual registers here hang indefinitely on read, even
            # though writing the same attribute is instant -- see
            # docstring). Synchronous, single connection, no threading --
            # also explained in the docstring.
            pid.input = pair["in"]
            pid.output_direct = pair["out"]
            pid.setpoint = current_native
            pid.min_voltage = args.out_min_voltage
            pid.max_voltage = args.out_max_voltage
            pid.p = p_val
            pid.i = i_val
            pid.ival = 0.0

            pid_cache.update(p=p_val, i=i_val, setpoint=current_native)
            pid_state["engaged"] = True
            pid_state["channel"] = ch
            btn_engage.label.set_text("Disengage PID")
        else:
            do_snapshot_and_reset()
            pid.output_direct = "off"
            pid.p = 0.0
            pid.i = 0.0
            pid_cache.update(p=0.0, i=0.0)
            pid_state["engaged"] = False
            btn_engage.label.set_text("Engage PID")
        update_pid_status()
        fig.canvas.draw_idle()

    def on_apply_clicked(event):
        if twiddle["active"]:
            return
        do_snapshot_and_reset()
        p_val = _parse_float(box_p.text, pid_cache["p"])
        i_val = _parse_float(box_i.text, pid_cache["i"])
        pid.p = p_val
        pid.i = i_val
        pid_cache.update(p=p_val, i=i_val)
        update_pid_status()
        fig.canvas.draw_idle()

    btn_engage.on_clicked(on_engage_toggle)
    btn_apply.on_clicked(on_apply_clicked)

    # -- Auto-tune (twiddle) ----------------------------------------------
    fig.text(0.01, 0.19, "Auto-tune (twiddle)", fontsize=9, fontweight="bold")

    ax_twiddle = fig.add_axes([0.01, 0.14, 0.13, 0.04])
    btn_twiddle = Button(ax_twiddle, "Start Auto-tune")

    twiddle_status_text = fig.text(
        0.01, 0.10, "", fontsize=6.8, va="top", family="monospace",
    )

    def twiddle_apply(p, i):
        # Write-only, same rationale as the manual PID panel (see
        # docstring): never read pid.* back. Also reset the integrator so
        # a previous trial's residual state doesn't bias this one's
        # measurement.
        pid.p = p
        pid.i = i
        pid.ival = 0.0
        pid_cache.update(p=p, i=i)
        box_p.set_val(f"{p:.5g}")
        box_i.set_val(f"{i:.5g}")
        update_pid_status()

    def twiddle_render_status():
        if twiddle["active"]:
            header = f"tuning: sweep {twiddle['sweeps']}/{args.twiddle_max_sweeps}\n"
        elif twiddle["log"]:
            header = "auto-tune idle\n"
        else:
            header = ""
        twiddle_status_text.set_text(header + "\n".join(twiddle["log"][-4:]))

    def twiddle_start_trial(now, p, i):
        twiddle_apply(p, i)
        twiddle["wait_until"] = now + args.twiddle_settle
        twiddle["measure_until"] = None
        twiddle["measure_samples"] = []

    def twiddle_trial_params(idx, sign):
        params = list(twiddle["best_params"])
        pmax = args.p_max if idx == 0 else args.i_max
        # Symmetric clamp -- an inverting actuator needs negative P/I to be
        # corrective (measured directly: forcing OUT1 from 0.05V to 0.75V
        # moved IN1 DOWN, not up), so twiddle must be free to walk into
        # negative gains, not just [0, max].
        params[idx] = clamp(params[idx] + sign * twiddle["steps"][idx], -pmax, pmax)
        return params

    def twiddle_next_trial(now):
        idx = twiddle["idx"]
        if twiddle["stage"] == "baseline":
            params = list(twiddle["best_params"])
        elif twiddle["stage"] == "plus":
            params = twiddle_trial_params(idx, +1)
        else:  # "minus"
            params = twiddle_trial_params(idx, -1)
        twiddle_start_trial(now, *params)

    def twiddle_finish_if_converged(now):
        if sum(twiddle["steps"]) < 0.01 * twiddle["step0_sum"]:
            twiddle_stop(now, f"converged: P={twiddle['best_params'][0]:.4g} I={twiddle['best_params'][1]:.4g}")
            return True
        if twiddle["sweeps"] >= args.twiddle_max_sweeps:
            twiddle_stop(now, f"max sweeps: P={twiddle['best_params'][0]:.4g} I={twiddle['best_params'][1]:.4g}")
            return True
        return False

    def twiddle_advance(now, cost):
        twiddle["idx"] = (twiddle["idx"] + 1) % len(twiddle["best_params"])
        if twiddle["idx"] == 0:
            # A sweep (both P and I attempted) just completed -- log ONE
            # point for it: this last trial's raw cost, and the running
            # average of every trial measured so far this lap. See the
            # "sweep_costs"/"sweep_avg" comment at twiddle's init for why
            # this is per-sweep, not per-trial.
            twiddle["sweeps"] += 1
            twiddle["sweep_costs"].append(cost)
            twiddle["sweep_avg"].append(twiddle["cost_sum"] / twiddle["cost_n"])
        if twiddle_finish_if_converged(now):
            return
        twiddle["stage"] = "plus"
        twiddle_next_trial(now)

    def twiddle_handle_result(now, cost):
        idx = twiddle["idx"]
        name = twiddle["names"][idx]
        step = twiddle["steps"][idx]

        twiddle["cost_sum"] += cost
        twiddle["cost_n"] += 1

        if twiddle["stage"] == "baseline":
            twiddle["best_cost"] = cost
            twiddle["sweep_costs"].append(cost)
            twiddle["sweep_avg"].append(twiddle["cost_sum"] / twiddle["cost_n"])
            twiddle["log"].append(f"baseline cost={cost:.3e}")
            twiddle["stage"] = "plus"
            twiddle_next_trial(now)
            return

        if twiddle["stage"] == "plus":
            if cost < twiddle["best_cost"]:
                twiddle["best_params"] = twiddle_trial_params(idx, +1)
                twiddle["best_cost"] = cost
                twiddle["steps"][idx] *= 1.1
                twiddle["log"].append(f"{name} +{step:.4g} -> accepted, cost={cost:.3e}")
                twiddle_advance(now, cost)
            else:
                twiddle["stage"] = "minus"
                twiddle_next_trial(now)
            return

        # stage == "minus"
        if cost < twiddle["best_cost"]:
            twiddle["best_params"] = twiddle_trial_params(idx, -1)
            twiddle["best_cost"] = cost
            twiddle["steps"][idx] *= 1.1
            twiddle["log"].append(f"{name} -{step:.4g} -> accepted, cost={cost:.3e}")
        else:
            twiddle["steps"][idx] *= 0.9
            twiddle["log"].append(f"{name} +/-{step:.4g} -> no improvement, kept {twiddle['best_params'][idx]:.4g}")
        twiddle_advance(now, cost)

    def twiddle_tick(now, sample):
        if twiddle["wait_until"] is not None and now < twiddle["wait_until"]:
            return
        if twiddle["measure_until"] is None:
            twiddle["measure_until"] = now + args.twiddle_measure
            twiddle["measure_samples"] = []
            return
        if now < twiddle["measure_until"]:
            twiddle["measure_samples"].append(sample)
            return
        samples = twiddle["measure_samples"]
        cost = float(np.std(samples)) if len(samples) > 1 else float("inf")
        twiddle_handle_result(now, cost)

    def twiddle_snapshot_trend():
        """Freeze the 4th panel's current lap as a faded ghost (same
        mechanism/intent as do_snapshot_and_reset for the strip-chart
        panels above), then start a fresh lap at sweep 0. Called both when
        a new auto-tune run begins (so successive runs' trends can be
        compared) and mid-run if a single run's sweep count would exceed
        the display window, so it laps the same way the timed panels do."""
        if twiddle["sweep_costs"]:
            twiddle["ghost_sweeps"] = list(range(len(twiddle["sweep_costs"])))
            twiddle["ghost_costs"] = list(twiddle["sweep_costs"])
            twiddle["ghost_avg"] = list(twiddle["sweep_avg"])
        twiddle["sweep_costs"] = []
        twiddle["sweep_avg"] = []
        twiddle["cost_sum"] = 0.0
        twiddle["cost_n"] = 0
        twiddle["sweep_origin"] = twiddle["sweeps"]

    def twiddle_begin(now):
        if pid_state["engaged"]:
            do_snapshot_and_reset()
        else:
            on_engage_toggle(None)  # already snapshots as part of engaging
        twiddle["best_params"] = [pid_cache["p"], pid_cache["i"]]
        twiddle["steps"] = [
            max(abs(twiddle["best_params"][0]), 0.01) * 0.5,
            max(abs(twiddle["best_params"][1]), 0.5) * 0.5,
        ]
        twiddle["step0_sum"] = sum(twiddle["steps"])
        twiddle["best_cost"] = None
        twiddle["idx"] = 0
        twiddle["stage"] = "baseline"
        twiddle["sweeps"] = 0
        twiddle["log"] = []
        twiddle_snapshot_trend()  # archive previous run's trend as ghost
        twiddle["active"] = True
        twiddle_next_trial(now)
        twiddle_render_status()

    def twiddle_stop(now, reason=""):
        twiddle["active"] = False
        twiddle_apply(*twiddle["best_params"])
        do_snapshot_and_reset()
        btn_twiddle.label.set_text("Start Auto-tune")
        if reason:
            twiddle["log"].append(reason)
        twiddle_render_status()

    def on_twiddle_toggle(event):
        now = time.time() - t0
        if twiddle["active"]:
            twiddle_stop(now, "stopped by user")
        else:
            btn_twiddle.label.set_text("Stop Auto-tune")
            twiddle_begin(now)
        fig.canvas.draw_idle()

    btn_twiddle.on_clicked(on_twiddle_toggle)

    on_select(selected["ch"])
    update_pid_status()
    twiddle_render_status()

    value_text = fig.text(
        0.5, 0.985, "", ha="center", va="top",
        fontsize=11, family="monospace",
    )

    AUTOSCALE_LOOKBACK_S = 2.0
    autoscale_lookback_n = max(int(AUTOSCALE_LOOKBACK_S * 1000 / args.interval), 5)
    TREND_RECENT_N = 25  # 4th panel's idle-mode window: last N poll cycles
    TREND_SWEEP_WINDOW = args.twiddle_max_sweeps  # 4th panel's tuning-mode window: sweeps per lap

    def ylim_from_values(data, pad_frac=0.15, min_pad=1e-6):
        if not data:
            return None
        lo, hi = min(data), max(data)
        if hi - lo < min_pad:
            lo, hi = lo - min_pad, hi + min_pad
        else:
            pad = (hi - lo) * pad_frac
            lo, hi = lo - pad, hi + pad
        return lo, hi

    def recent_ylim(buf, pad_frac=0.15, min_pad=1e-6):
        return ylim_from_values(list(buf)[-autoscale_lookback_n:], pad_frac, min_pad)

    def live_xy(buf):
        origin = t_apply0["t"]
        xs, ys = [], []
        for ti, v in zip(t_buf, buf):
            if ti >= origin:
                xs.append(ti - origin)
                ys.append(v)
        return xs, ys

    def poll_and_read():
        t = time.time() - t0
        pair = pairs[selected["ch"]]
        # Re-arm the scope and wait out one acquisition before trusting
        # the buffer -- see docstring. ch1/ch2 share one trigger, so this
        # only needs to happen once per poll.
        rp.scope._start_acquisition()
        time.sleep(rearm_wait_s)
        raw_in = rp.scope._rawdata_ch1
        raw_out = rp.scope._rawdata_ch2
        sel_mean = raw_in.mean() / 2 ** 13 * pair["scale"]
        out_mean = raw_out.mean() / 2 ** 13  # DAC output: native +-1V, no ADC jumper scaling

        t_buf.append(t)
        sel_mean_buf.append(sel_mean)
        out_mean_buf.append(out_mean)

        rms_window_n = max(int(rms_state["window_s"] * 1000 / args.interval), 2)
        recent = list(sel_mean_buf)[-rms_window_n:]
        sel_rms = float(np.std(recent)) if len(recent) > 1 else 0.0
        sel_rms_buf.append(sel_rms)
        return t, sel_mean, sel_rms, out_mean

    def update(_frame):
        t, sel_mean, sel_rms, out_mean = poll_and_read()
        ch = selected["ch"]
        pair = pairs[ch]

        if twiddle["active"]:
            twiddle_tick(t, sel_mean)
            twiddle_render_status()
            # Lap the 4th panel's own strip-chart if this run's sweep count
            # has outgrown the display window -- same idea as the
            # sweep_window check below, just counted in sweeps not seconds.
            if (twiddle["sweeps"] - twiddle["sweep_origin"]) >= TREND_SWEEP_WINDOW:
                twiddle_snapshot_trend()

        # Strip-chart style: fixed [0, sweep_window] x-axis, never
        # scrolling. Once a sweep fills the box, archive it as the ghost
        # and start the next sweep at x=0 on top of it -- same mechanism
        # Engage/Apply/channel-switch use to trigger an immediate reset,
        # just fired automatically by elapsed time here instead of a
        # button click.
        if t - t_apply0["t"] >= args.sweep_window:
            do_snapshot_and_reset()

        sx, sy = live_xy(sel_mean_buf)
        line_sel.set_data(sx, sy)
        rx, ry = live_xy(sel_rms_buf)
        line_rms.set_data(rx, ry)
        ox, oy = live_xy(out_mean_buf)
        line_out.set_data(ox, oy)

        for ax in (ax_sel, ax_rms, ax_out):
            ax.set_xlim(0, args.sweep_window)

        ylim = recent_ylim(sel_mean_buf)
        if ylim:
            ax_sel.set_ylim(*ylim)
        ylim = recent_ylim(sel_rms_buf)
        if ylim:
            ax_rms.set_ylim(*ylim)
        ylim = recent_ylim(out_mean_buf)
        if ylim:
            ax_out.set_ylim(*ylim)

        # RMS is frequently near/at zero, where fixed-point notation just
        # prints "0.0000" with no information; scientific notation keeps
        # the actual magnitude visible. The selected input/output values
        # are normal-scale, so they stay fixed-point.
        value_text.set_text(
            f"{ch}: {sel_mean:+.4f} V (RMS {sel_rms:.3e} V, window={rms_state['window_s']*1000:.0f} ms)   "
            f"{pair['out'].upper()}: {out_mean:+.4f} V"
        )

        # Numerical ghost-vs-live comparison: average RMS of the previous
        # full sweep vs. average RMS of the current sweep so far. Negative
        # % = current sweep is quieter (PID is helping); positive = worse.
        ghost_mean = comparison["ghost_rms_mean"]
        if ghost_mean is not None and ry:
            live_mean = float(np.mean(ry))
            pct = (live_mean - ghost_mean) / ghost_mean * 100.0 if ghost_mean != 0 else float("nan")
            color = "tab:green" if pct < -1 else "tab:red" if pct > 1 else "0.3"
            rms_compare_text.set_text(
                f"ghost avg: {ghost_mean:.3e} V\nlive avg:  {live_mean:.3e} V\nΔ {pct:+.1f}%"
            )
            rms_compare_text.set_color(color)
        else:
            rms_compare_text.set_text("")

        # 4th panel -- see comment at ax_trend creation. While tuning, it's
        # a fixed-[0, TREND_SWEEP_WINDOW] strip-chart just like the panels
        # above: the just-completed lap freezes as a faded ghost (drawn on
        # the SAME x-range) while the current lap draws live on top, laid
        # out by sweep number left-to-right. Idle, it's repurposed to show
        # a trailing RMS window instead, so the ghost is hidden then.
        if twiddle["active"]:
            sweep_x = list(range(len(twiddle["sweep_costs"])))
            line_trend_raw.set_color("0.4")
            line_trend_raw.set_data(sweep_x, twiddle["sweep_costs"])
            line_trend_best.set_data(sweep_x, twiddle["sweep_avg"])
            line_trend_ghost_raw.set_data(twiddle["ghost_sweeps"], twiddle["ghost_costs"])
            line_trend_ghost_best.set_data(twiddle["ghost_sweeps"], twiddle["ghost_avg"])
            ax_trend.set_xlim(0, TREND_SWEEP_WINDOW)
            ylim = ylim_from_values(twiddle["sweep_costs"] or twiddle["ghost_costs"])
            if ylim:
                ax_trend.set_ylim(*ylim)
            ax_trend.set_ylabel("auto-tune cost (V, stddev)")
            ax_trend.set_xlabel(f"sweep # (wraps every {TREND_SWEEP_WINDOW}) -- gray=raw, purple=running avg")
        else:
            recent = list(sel_rms_buf)[-TREND_RECENT_N:]
            xs = list(range(-len(recent) + 1, 1))
            line_trend_raw.set_data(xs, recent)
            line_trend_best.set_data([], [])
            line_trend_ghost_raw.set_data([], [])
            line_trend_ghost_best.set_data([], [])
            if xs:
                ax_trend.set_xlim(xs[0], xs[-1] if xs[-1] > xs[0] else xs[0] + 1)
            ylim = ylim_from_values(recent)
            if ylim:
                ax_trend.set_ylim(*ylim)
            line_trend_raw.set_color(pair["color"])
            ax_trend.set_ylabel(f"{ch} RMS, last {TREND_RECENT_N} cycles (V)")
            ax_trend.set_xlabel("cycles ago (0 = now)")

        return [
            line_sel_ghost, line_sel, line_rms_ghost, line_rms, line_out_ghost, line_out,
            line_trend_ghost_raw, line_trend_raw, line_trend_ghost_best, line_trend_best,
            value_text, rms_compare_text, twiddle_status_text,
        ]

    ani = animation.FuncAnimation(
        fig, update, interval=args.interval, blit=False, cache_frame_data=False,
    )

    plt.show()


if __name__ == "__main__":
    main()

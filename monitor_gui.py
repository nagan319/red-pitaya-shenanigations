#!/usr/bin/env python3
"""
Live GUI monitor + PID tuner for IN1, IN2, OUT1, OUT2 -- run this while
pid_lock.py or anything else may already be connected to the board.

IN1/IN2 are read via rp.scope._rawdata_ch1/_rawdata_ch2 (raw FPGA scope
register reads, left at their default routing: ch1->in1, ch2->in2). This
was chosen over rp.sampler after live debugging showed rp.sampler.in1/
in2/out1/out2 reads a hardcoded 0.0 on this board's current bitstream --
confirmed with a real signal physically present and independently verified
on both a bench scope and the Red Pitaya's own web Oscilloscope app, and
confirmed NOT fixed by rebooting the board. rp.scope._rawdata_chN, by
contrast, reads real live data at default routing.

Each poll grabs a full scope acquisition buffer (data_length samples, ~8ms
at the default decimation=64) for each channel and takes its mean as that
poll's voltage reading. "RMS" here is the rolling standard deviation of
that mean-value trace over the trailing window (not the standard deviation
*within* one 8ms buffer -- that would measure instantaneous ripple, not
"how much has this signal been drifting lately"). A radio selector picks
the window length: "short: PID calibration" (25ms, effectively un-averaged
-- shows real transient/ringing while tuning gains) or "long: steady-state
evaluation" (2.5s -- shows residual drift once locked).

IN1 and IN2 typically sit at very different DC levels (only one has the
laser on it), so a radio-button selector picks which one drives the
"selected channel" trace/RMS panel; the other channel's RMS panel is
hidden (not just switched) so the visible one expands to fill the space.

Y-axis autoscaling looks only at the last ~2s of each buffer, not the
full displayed history, so a transient still visible near the left edge
doesn't keep the axis stretched wide and flatten current jitter out of
view.

PID panel: P/I fields (D is a text field for symmetry but is a no-op --
this PyRPL build's Pid class has the D register commented out upstream,
same as pid_lock.py's own "D is for do not use!" note) plus "Engage PID"
(arms rp.pid0 on the selected channel: input=inN, output_direct=outN,
setpoint = the channel's current reading, output clamped to
[--out-min-voltage, --out-max-voltage]) and "Apply Gains" (pushes the P/I
fields to the already-armed loop without resetting the lock). Both actions
drive REAL DAC output voltage the moment you click Engage -- treat it like
you would pid_lock.py.

Every Engage/Apply click also freezes the selected-channel and RMS traces
since the *previous* click as a faded "ghost" line, and restarts the live
trace from x=0, both sharing the same relative time axis -- so the ghost
(left of x=0) and the new live trace (right of x=0) sit directly next to
each other at matching scale, letting you compare before/after a gain
change by eye. OUT1/OUT2's panel keeps absolute elapsed time (unaffected
by Engage/Apply) since it isn't part of the before/after comparison.

The actual pid.* register writes triggered by Engage/Apply run on a
background thread, not the main/plotting thread. Live debugging found
this board's register access is unpredictably flaky at a broader level
than initially thought -- not just specific registers (pid.i and
pid.max_voltage reads hang indefinitely while writing the exact same
attributes is instant), but occasionally the connection/module-construction
sequence itself. There is no software fix for genuinely flaky FPGA
register access, so instead of letting a hung register write freeze the
whole Qt event loop (which is what "Engage PID" used to do -- looks like
the whole app crashed, but it's actually just permanently blocked on a
socket read), the write happens off the main thread so the plot keeps
updating and the rest of the UI stays responsive even if that one
operation never returns. The PID status panel shows "in progress" while
a write is pending; if it never clears, that particular click hit a hung
register and the fix is to restart the script (there's no clean way to
cancel a blocked socket read from Python).

OUT1/OUT2 monitoring is still read via rp.sampler as a best effort -- no
verified-working hardware readback exists for them on this board (see the
Sampler/Scope-mux debugging above); treat that trace as unverified. This
does NOT affect the PID's actual output -- rp.pid0 drives the DAC directly
in hardware, independent of whether we can read it back in software.

Connects with pyrpl.redpitaya.RedPitaya directly (the low-level connection
class) instead of the full Pyrpl(...) wrapper, for two reasons:
  1. Pyrpl(...) also builds the NetworkAnalyzer software module, whose
     setup() reads a "minbw" hardware register that intermittently reads
     back 0 on this board, causing a ZeroDivisionError on connect.
  2. It lets us run under our own monitor_server process (distinct port
     and binary name) instead of the default one, so connecting this
     script does not kill/restart the monitor_server that another PyRPL
     script (e.g. pid_lock.py) may already be using.
reloadfpga is forced off so this never reflashes the FPGA (which would
glitch/reset a concurrently running PID loop).

Run with (from repo root):

    pyrpl-venv/bin/python3 monitor_gui.py

Optional flags: --hostname, --port, --window, --interval, --decimation,
--adc1-scale, --adc2-scale, --p-init, --i-init, --out-min-voltage,
--out-max-voltage. Run with --help for details.
"""

import argparse
import threading
import time
from collections import deque

import numpy as np
import matplotlib
matplotlib.use("Qt5Agg")
import matplotlib.pyplot as plt
import matplotlib.animation as animation
from matplotlib.widgets import RadioButtons, TextBox, Button

from pyrpl.redpitaya import RedPitaya


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", default="10.42.0.98", help="Red Pitaya IP address")
    parser.add_argument("--port", type=int, default=2223, help="Monitor server port (kept distinct from PyRPL's default 2222 so this runs alongside another connection)")
    parser.add_argument("--server-name", default="monitor_server_gui", help="Monitor server binary/process name on the board (kept distinct so this doesn't kill another script's server)")
    parser.add_argument("--window", type=float, default=15.0, help="Total seconds of history shown in the plot (rolling -- older data scrolls off, doesn't keep expanding)")
    parser.add_argument("--interval", type=float, default=20, help="Poll interval in milliseconds")
    parser.add_argument("--decimation", type=int, default=64, help="Scope decimation (8ns * decimation per sample; 64 = 1.9 MS/s, ~8ms per acquisition buffer)")
    parser.add_argument("--adc1-scale", type=float, default=20.0, help="V per normalized unit for IN1 (20.0=HV jumper, 1.0=LV jumper)")
    parser.add_argument("--adc2-scale", type=float, default=20.0, help="V per normalized unit for IN2 (20.0=HV jumper, 1.0=LV jumper)")
    parser.add_argument("--p-init", type=float, default=0.05, help="Initial P gain shown in the PID panel")
    parser.add_argument("--i-init", type=float, default=20.0, help="Initial I gain (Hz, unity-gain frequency) shown in the PID panel")
    parser.add_argument("--out-min-voltage", type=float, default=0.0, help="PID output clamp minimum (V)")
    parser.add_argument("--out-max-voltage", type=float, default=0.8, help="PID output clamp maximum (V) -- matches the ~0.8V practical DAC ceiling noted in CLAUDE.md")
    return parser.parse_args()


def main():
    args = parse_args()

    print(f"Connecting to Red Pitaya at {args.hostname} (own monitor server on port {args.port})...")
    rp = RedPitaya(
        hostname=args.hostname,
        config=None,
        gui=False,
        reloadfpga=False,
        reloadserver=False,
        port=args.port,
        monitor_server_name=args.server_name,
    )
    rp.scope.decimation = args.decimation
    pid = rp.pid0
    print(f"Connected. scope.decimation={rp.scope.decimation}. Close the plot window or Ctrl+C to stop.")
    print("NOTE: OUT1/OUT2 readback is unverified on this board (see script docstring) -- IN1/IN2 are the trustworthy traces.")
    print("NOTE: clicking 'Engage PID' drives real DAC output voltage immediately.")

    in_channels = {
        "IN1": (args.adc1_scale, "tab:blue", lambda: rp.scope._rawdata_ch1),
        "IN2": (args.adc2_scale, "tab:orange", lambda: rp.scope._rawdata_ch2),
    }
    out_channels = [
        ("OUT1 (unverified)", "tab:green", lambda: rp.sampler.out1),
        ("OUT2 (unverified)", "tab:red", lambda: rp.sampler.out2),
    ]

    rms_presets = {
        "short: PID calibration": 0.025,
        "long: steady-state evaluation": 2.5,
    }
    rms_state = {"window_s": rms_presets["short: PID calibration"]}

    maxlen = int(max(args.window * 1000 / args.interval, 100) * 3)
    t_buf = deque(maxlen=maxlen)
    mean_bufs = {name: deque(maxlen=maxlen) for name in in_channels}
    rms_bufs = {name: deque(maxlen=maxlen) for name in in_channels}
    out_bufs = {name: deque(maxlen=maxlen) for name, _, _ in out_channels}

    selected = {"ch": "IN1"}
    t_apply0 = {"t": 0.0}
    pid_state = {"engaged": False, "channel": None}
    # Cache of what we last WROTE to pid0 -- never read pid.* back after
    # writing (see on_engage_toggle for why: some registers hang on read).
    pid_cache = {"p": 0.0, "i": 0.0, "setpoint": 0.0}
    # Handoff between the button callback (main thread) and the background
    # thread that does the actual pid.* writes, which can hang. Only the
    # main thread reads/clears "kind"; only the background thread's done()
    # sets "pending"/"success"/"error" -- simple enough to be GIL-safe.
    pid_op = {"pending": False, "kind": None, "success": None, "error": None}

    fig = plt.figure(figsize=(11, 12))
    fig.canvas.manager.set_window_title("Red Pitaya IO Monitor")
    gs = fig.add_gridspec(4, 1, left=0.16, right=0.97, top=0.93, bottom=0.06, hspace=0.45)
    ax_sel = fig.add_subplot(gs[0])
    ax_rms1 = fig.add_subplot(gs[1], sharex=ax_sel)
    ax_rms2 = fig.add_subplot(gs[2], sharex=ax_sel)
    ax_out = fig.add_subplot(gs[3])

    (line_sel_ghost,) = ax_sel.plot([], [], color="tab:blue", lw=1.2, alpha=0.35)
    (line_sel,) = ax_sel.plot([], [], color="tab:blue", lw=1.2)
    ax_sel.set_ylabel("Selected channel (V)")
    ax_sel.grid(True, alpha=0.3)
    ax_sel.axvline(0, color="0.5", lw=0.8, ls="--")

    (line_rms1_ghost,) = ax_rms1.plot([], [], color="tab:blue", lw=1.0, alpha=0.35)
    (line_rms1,) = ax_rms1.plot([], [], color="tab:blue", lw=1.0)
    ax_rms1.set_ylabel("IN1 RMS (V)")
    ax_rms1.grid(True, alpha=0.3)
    ax_rms1.axvline(0, color="0.5", lw=0.8, ls="--")
    ax_rms1.set_xlabel("Time since last Engage/Apply (s)")

    (line_rms2_ghost,) = ax_rms2.plot([], [], color="tab:orange", lw=1.0, alpha=0.35)
    (line_rms2,) = ax_rms2.plot([], [], color="tab:orange", lw=1.0)
    ax_rms2.set_ylabel("IN2 RMS (V)")
    ax_rms2.grid(True, alpha=0.3)
    ax_rms2.axvline(0, color="0.5", lw=0.8, ls="--")
    ax_rms2.set_xlabel("Time since last Engage/Apply (s)")

    rms_axes = {"IN1": ax_rms1, "IN2": ax_rms2}
    rms_live_lines = {"IN1": line_rms1, "IN2": line_rms2}
    rms_ghost_lines = {"IN1": line_rms1_ghost, "IN2": line_rms2_ghost}
    rms_pos_full = gs[1:3, 0].get_position(fig).frozen()

    out_lines = {}
    for name, color, _ in out_channels:
        (line,) = ax_out.plot([], [], label=name, color=color, lw=1.0)
        out_lines[name] = line
    ax_out.set_ylabel("Output (V, unverified)")
    ax_out.set_xlabel("Time (s)")
    ax_out.grid(True, alpha=0.3)
    ax_out.legend(loc="upper right", fontsize=8)

    # -- Channel selector --------------------------------------------------
    rax = fig.add_axes([0.005, 0.86, 0.11, 0.09])
    rax.set_title("Channel", fontsize=9, fontweight="bold")
    radio = RadioButtons(rax, list(in_channels.keys()))

    def on_select(label):
        selected["ch"] = label
        ax_sel.set_ylabel(f"{label} (V)")
        for name, ax in rms_axes.items():
            if name == label:
                ax.set_visible(True)
                ax.set_position(rms_pos_full)
            else:
                ax.set_visible(False)
        line_sel_ghost.set_data([], [])
        for gline in rms_ghost_lines.values():
            gline.set_data([], [])
        fig.canvas.draw_idle()

    radio.on_clicked(on_select)
    on_select(selected["ch"])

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

    def update_pid_status():
        state = "ENGAGED" if pid_state["engaged"] else "disengaged"
        ch_str = pid_state["channel"] or "-"
        busy_line = (
            f"[{pid_op['kind']} in progress -- board may\n be slow/unresponsive]\n"
            if pid_op["pending"] else ""
        )
        pid_status_text.set_text(
            busy_line +
            f"PID: {state} (ch={ch_str})\n"
            f"p={pid_cache['p']:.4g}   i={pid_cache['i']:.4g} Hz\n"
            f"setpoint={pid_cache['setpoint']:.4f} (native)\n"
            f"out limits=[{args.out_min_voltage:.2f},\n"
            f"            {args.out_max_voltage:.2f}] V\n"
            f"D field: ignored -- not supported\n"
            f"by this board's PyRPL build"
        )

    def do_snapshot_and_reset():
        """Freeze the current selected-channel/RMS trace as a ghost, then
        restart the live trace's clock at 0 so the next segment can be
        compared against it on the same relative time axis."""
        if not t_buf:
            return
        ch = selected["ch"]
        t_click = t_buf[-1]
        origin = t_click - args.window / 2.0
        gt, gsel, grms = [], [], []
        for ti, mv, rv in zip(t_buf, mean_bufs[ch], rms_bufs[ch]):
            if ti >= origin:
                gt.append(ti - t_click)
                gsel.append(mv)
                grms.append(rv)
        line_sel_ghost.set_data(gt, gsel)
        for name, gline in rms_ghost_lines.items():
            gline.set_data(gt if name == ch else [], grms if name == ch else [])
        t_apply0["t"] = t_click

    def _run_pid_op(kind, work_fn):
        """Run work_fn() (pure pid.* writes, no matplotlib/Qt calls) on a
        background thread so a hung register access can't freeze the GUI.
        Completion is picked up by update() polling pid_op each frame."""
        pid_op.update(pending=True, kind=kind, success=None, error=None)

        def worker():
            try:
                work_fn()
                pid_op.update(pending=False, success=True, error=None)
            except Exception as e:
                pid_op.update(pending=False, success=False, error=repr(e))

        threading.Thread(target=worker, daemon=True).start()

    def on_engage_toggle(event):
        if pid_op["pending"]:
            return  # a previous click is still in flight -- ignore
        ch = selected["ch"]
        if not pid_state["engaged"]:
            scale = in_channels[ch][0]
            pid_input = "in1" if ch == "IN1" else "in2"
            pid_output = "out1" if ch == "IN1" else "out2"
            current_native = (mean_bufs[ch][-1] / scale) if mean_bufs[ch] else 0.0
            p_val = _parse_float(box_p.text, 0.0)
            i_val = _parse_float(box_i.text, 0.0)

            do_snapshot_and_reset()
            pid_cache.update(p=p_val, i=i_val, setpoint=current_native)
            pid_state["channel"] = ch
            btn_engage.label.set_text("Engaging...")

            def work():
                # Write-only: never read a pid.* attribute back. Live
                # debugging found individual registers here (pid.i,
                # pid.max_voltage) hang indefinitely on read even though
                # writing the same attribute is instant -- same "certain
                # registers are flaky" pattern as Scope/Sampler elsewhere
                # in this script, just different registers.
                pid.input = pid_input
                pid.output_direct = pid_output
                pid.setpoint = current_native
                pid.min_voltage = args.out_min_voltage
                pid.max_voltage = args.out_max_voltage
                pid.p = p_val
                pid.i = i_val
                pid.ival = 0.0

            _run_pid_op("engage", work)
        else:
            do_snapshot_and_reset()
            pid_cache.update(p=0.0, i=0.0)
            btn_engage.label.set_text("Disengaging...")

            def work():
                pid.output_direct = "off"
                pid.p = 0.0
                pid.i = 0.0

            _run_pid_op("disengage", work)
        update_pid_status()
        fig.canvas.draw_idle()

    def on_apply_clicked(event):
        if pid_op["pending"]:
            return
        do_snapshot_and_reset()
        p_val = _parse_float(box_p.text, pid_cache["p"])
        i_val = _parse_float(box_i.text, pid_cache["i"])
        pid_cache.update(p=p_val, i=i_val)

        def work():
            pid.p = p_val
            pid.i = i_val

        _run_pid_op("apply", work)
        update_pid_status()
        fig.canvas.draw_idle()

    def poll_pid_op():
        """Called every frame from update(); picks up completion of a
        background pid_op and reflects it in the button/status text."""
        if pid_op["pending"] or pid_op["kind"] is None:
            return
        kind, success, error = pid_op["kind"], pid_op["success"], pid_op["error"]
        pid_op.update(kind=None, success=None, error=None)
        if kind == "engage":
            if success:
                pid_state["engaged"] = True
                btn_engage.label.set_text("Disengage PID")
            else:
                pid_state["channel"] = None
                btn_engage.label.set_text("Engage PID")
                print(f"Engage failed: {error}")
        elif kind == "disengage":
            pid_state["engaged"] = False
            btn_engage.label.set_text("Engage PID")
            if not success:
                print(f"Disengage failed: {error}")
        elif kind == "apply":
            if not success:
                print(f"Apply failed: {error}")
        update_pid_status()

    btn_engage.on_clicked(on_engage_toggle)
    btn_apply.on_clicked(on_apply_clicked)
    update_pid_status()

    value_text = fig.text(
        0.5, 0.985, "", ha="center", va="top",
        fontsize=11, family="monospace",
    )

    AUTOSCALE_LOOKBACK_S = 2.0
    autoscale_lookback_n = max(int(AUTOSCALE_LOOKBACK_S * 1000 / args.interval), 5)

    def recent_ylim(*buffers, pad_frac=0.15, min_pad=1e-6):
        data = []
        for buf in buffers:
            data.extend(list(buf)[-autoscale_lookback_n:])
        if not data:
            return None
        lo, hi = min(data), max(data)
        if hi - lo < min_pad:
            lo, hi = lo - min_pad, hi + min_pad
        else:
            pad = (hi - lo) * pad_frac
            lo, hi = lo - pad, hi + pad
        return lo, hi

    def live_xy(buf):
        origin = t_apply0["t"]
        xs, ys = [], []
        for ti, v in zip(t_buf, buf):
            if ti >= origin:
                xs.append(ti - origin)
                ys.append(v)
        return xs, ys

    t0 = time.time()

    def poll_and_read():
        t = time.time() - t0
        means = {}
        for name, (scale, _, reader) in in_channels.items():
            raw = reader()
            means[name] = raw.mean() / 2 ** 13 * scale
        outs = {name: reader() for name, _, reader in out_channels}

        t_buf.append(t)
        for name in in_channels:
            mean_bufs[name].append(means[name])
        for name, _, _ in out_channels:
            out_bufs[name].append(outs[name])

        rms_window_n = max(int(rms_state["window_s"] * 1000 / args.interval), 2)
        rmss = {}
        for name in in_channels:
            recent = list(mean_bufs[name])[-rms_window_n:]
            rmss[name] = float(np.std(recent)) if len(recent) > 1 else 0.0
            rms_bufs[name].append(rmss[name])
        return t, means, rmss, outs

    def update(_frame):
        t, means, rmss, outs = poll_and_read()
        poll_pid_op()

        ch = selected["ch"]
        sel_x, sel_y = live_xy(mean_bufs[ch])
        line_sel.set_data(sel_x, sel_y)
        for name in in_channels:
            rx, ry = live_xy(rms_bufs[name])
            rms_live_lines[name].set_data(rx, ry)
        for name, _, _ in out_channels:
            out_lines[name].set_data(t_buf, out_bufs[name])

        # Rolling window of fixed total width args.window: the ghost
        # (negative x) and live trace (positive x) initially share it
        # 50/50 around x=0 (the last Engage/Apply); once the live trace
        # runs past its half, the whole window slides forward with it
        # instead of continuing to grow (that growth was the previous
        # bug -- data kept getting visually "compressed" as the axis
        # kept stretching wider forever).
        rel_now = t - t_apply0["t"]
        half = args.window / 2.0
        x_max = max(rel_now, half)
        x_min = x_max - args.window
        for ax in (ax_sel, ax_rms1, ax_rms2):
            ax.set_xlim(x_min, x_max)
        t_min = max(0.0, t - args.window)
        ax_out.set_xlim(t_min, max(t, args.window))

        ylim = recent_ylim(mean_bufs[ch])
        if ylim:
            ax_sel.set_ylim(*ylim)

        for name, ax in rms_axes.items():
            if ax.get_visible():
                ylim = recent_ylim(rms_bufs[name])
                if ylim:
                    ax.set_ylim(*ylim)

        ylim = recent_ylim(*(out_bufs[name] for name, _, _ in out_channels))
        if ylim:
            ax_out.set_ylim(*ylim)

        # RMS and OUT1/OUT2 are frequently near/at zero, where fixed-point
        # notation just prints "0.0000" with no information; scientific
        # notation keeps the actual magnitude visible. The selected
        # channel's own voltage is normal-scale, so it stays fixed-point.
        out_text = "  ".join(f"{name}: {outs[name]:+.3e} V" for name, _, _ in out_channels)
        value_text.set_text(
            f"{ch}: {means[ch]:+.4f} V (RMS {rmss[ch]:.3e} V, window={rms_state['window_s']*1000:.0f} ms)   "
            f"IN1 RMS: {rmss['IN1']:.3e} V   IN2 RMS: {rmss['IN2']:.3e} V   "
            f"{out_text}"
        )

        return (
            [line_sel_ghost, line_sel, line_rms1_ghost, line_rms1, line_rms2_ghost, line_rms2]
            + list(out_lines.values()) + [value_text]
        )

    ani = animation.FuncAnimation(
        fig, update, interval=args.interval, blit=False, cache_frame_data=False,
    )

    plt.show()


if __name__ == "__main__":
    main()

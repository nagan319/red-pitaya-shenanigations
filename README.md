# Red Pitaya Shenanigations

This aims to be a guide on how to set up and use a Red Pitaya FPGA within the context of an AMO lab. It's based on my experience figuring out how to use the chip to lock the Weld Lab HeNe laser to a stable amplitude. 
My workflow is Linux-centric, so the steps for flashing the board and configuring network settings will be significantly different from Windows. If demand grows I'll consider writing a Windows analogue. The other sections are mostly system-agnostic, since Red Pitaya is accessed through SSH and runs Linux.

# Hardware Properties and Significance 

## General Specs

Current lab version is `STEM 125-14 Gen 2`. 

Based on AMD (Xilinx) Zynq 7010 SoC

Input/output channel properties as listed on their documentation:
```
ADC: 2 channels, 14-bit, 125 MS/s, DC-50 MHz
DAC: 2 channels, 14-bit, 125 MS/s, DC-50 MHz
Digital I/O: 16 GPIOs @ 3.3V
Analog I/O: 4 inputs (12-bit), 4 outputs (8-bit)
Jitter Performance: 20 ps RMS @ 40 MHz
```

- 125 MS/s means that a single cycle is 8 ns. 
- 14-bit means there are 2^14 (16384) distinct voltage levels
- Digital/analog IOs are slower and can be used for temperature sensors + other non-critical stuff
- Jitter performance: by how off the signal is (uses RMS value). This is very low jitter (good)
- Also has 512 MB RAM for Linux OS - not terrible but no heavy lifting

## Setting ADC Input Attenuation

This step is important! 

The two ADC (IN 1 and IN 2) channels on the RP have two modes of operation - low and high voltage.
The low-voltage mode has a range of plus minus 1V, while the high-voltage mode has a range of plus minus 20V.
If you run a photodiode or some other output source on the LV range, you could potentitally fry the op-amp (the input channel will be unusable).

If you take a look on the board, you'll see there are small black jumpers on the two input channels. You'll want to move them from 'LV' to 'HV' (look at the little letters on the board) before you take any input from high-voltage sources.

Note that the software does not know that you've moved these jumpers! If you're using the Red Pitaya GUI, make sure to select the corresponding LV/HV mode, and if you're writing custom scripts or using the CLI take this into account when doing math on raw integer values. 

# Flashing Linux Image to Red Pitaya 

This is for Linux! Which is highly recommended. Windows is similar but will require Balena Etcher instead of `dd` and probably clicking around some hidden menus to find IPs etc.

```
https://downloads.redpitaya.com/downloads/Unify/
```
Download
```
RedPitaya_OS_2.07-48_stable.img.zip
```
Around 1.6 gigs

```
cd ~/Downloads
unzip RedPitaya_OS_2.07-48_stable.img.zip
```

Look at your connected disks. Don't do anything with `nvme0n1` this is your laptop!

```
[I] ~❯ lsblk
NAME                                          MAJ:MIN RM   SIZE RO TYPE  MOUNTPOINTS
mmcblk0                                       179:0    0  29.7G  0 disk  
├─mmcblk0p1                                   179:1    0   973M  0 part  
└─mmcblk0p2                                   179:2    0  28.8G  0 part  
zram0                                         251:0    0  38.8G  0 disk  [SWAP]
nvme0n1                                       259:0    0 476.9G  0 disk  
├─nvme0n1p1                                   259:1    0   512M  0 part  /boot/efi
├─nvme0n1p2                                   259:2    0     1G  0 part  /boot
└─nvme0n1p3                                   259:3    0 475.4G  0 part  
  └─luks-9a4df429-48ac-4629-b0b4-4012f25cb437 252:0    0 475.4G  0 crypt /var
```

Something like this, with `mmcblk0` being the MicroSD card

```
[I] ~/Downloads❯ sudo dd if=RedPitaya_OS_2.07-48_stable.img of=/dev/mmcblk0 bs=4M status=progress conv=fsync
[I] ~/Downloads❯ sync
[I] ~/Downloads❯ sudo umount /dev/mmcblk0
```

# Connecting to Red Pitaya via Ethernet

This assumes your Red Pitaya is lying next to your laptop with nothing plugged in. 

- Connect the Red Pitaya to power.
- Wait for solid blue and green light and flashing red/yellow lights. 
- Connect Ethernet to your laptop.
- Check system connections using
```
nmcli connection show
```
- Look for connection type `ethernet`. If it exists, it will likely be called 'Wired connection 1'.
- We want to program this port for connecting to Red Pitaya. Use the following command:
```
sudo nmcli con add type ethernet ifname [DEVICE] con-name RP-Direct ipv4.method shared
```

- This adds an ethernet connection at the device specified. In my case it is called `enp0s31f6`, but this depends on the laptop your are using.
- The `shared` protocol is necessary since it assigns a static IP to your laptop, making it act as a router. Basically instead of having the Red Pitaya and laptop waiting for each other's IPs to get assigned the laptop takes the lead. 
- Now activate the connection:
```
sudo nmcli con up RP-Direct
```

- See if there are any neighboring IPs on the device (ethernet port):
```
ip neighbor show dev [DEVICE] 
```

- If a device is shown, good. Skip to the SSH step.  
- If not, check whether there's an active link between the laptop and the RP:
```
ip link show [DEVICE]
```

- If you get an output including `enp0s31f6: <BROADCAST,MULTICAST,UP,LOWER_UP>`, it means that they can see each other but the RP didn't get assigned an IP yet. 
- Try running:
```
sudo ip addr add 10.42.0.1/24 dev [DEVICE]
```
This particular IP is used since `10.42.x.x` is the standard range for the Linux 'shared' method, and `.1` is reserved for the 'gateway' or main node on that network.

- If the address is shown as 'already assigned', it means that the RP either timed out or didn't boot. 
- Unplug the Red Pitaya for a few seconds and plug it back in. If the ethernet lights are blinking, you're good. Otherwise the board may be fried.

- Ping every address on hte network:
```
ping -I enp0s31f6 10.42.0.255 -b
```

- Now check for neighbors again:
```
ip neighbor show dev enp0s31f6
```
- You should get an entry with the RP's MAC address.
- Ping the listed IP address
```
ping [ADDR]
```
This is not the MAC address. So for example I would write `ping 10.42.0.98`.

- If you receive packets, the connection is up. You can now SSH into the RP.
- SSH into Red Pitaya
```
ssh root@10.42.0.98
```
Password `root`

- Should get this message 
```
Welcome to Ubuntu 22.04.5 LTS (GNU/Linux 5.15.0-xilinx armv7l)

 * Documentation:  https://help.ubuntu.com
 * Management:     https://landscape.canonical.com
 * Support:        https://ubuntu.com/pro

This system has been minimized by removing packages and content that are
not required on a system that users do not log into.

To restore this content, you can run the 'unminimize' command.
##############################################################################
# Red Pitaya GNU/Linux Ecosystem
# Version: 2.07-3afd5c148
# Build: 48
# Branch: 
# Commit: 3afd5c148a4c80d7bcd37748e39b3f79a4e65ddd
# U-Boot: "redpitaya-v2022.3"
# Linux Kernel: "branch-redpitaya-v2024.1"
# Pro Applications: ""
##############################################################################
Last login: Wed Apr 23 05:18:29 2025
root@rp-f0f789:~# 
```

# Setting Terminal Profile

Red Pitaya uses a very minimal terminal profile, so it can give 'unknown terminal type' issues depending on the system that you're using. In order to avoid this, you can configure the terminal profile:
```
vi ~/.bashrc
```
Inside the file, scroll to the bottom using `G` and type
```
export TERM=xterm
```
Then press esc and type `:wq` to save and exit.

To apply saved settings, type:
```
source ~/.bashrc
```

To test that this works, you can type a command like `clear` and check that it works properly.

# System Check

Before using a Red Pitaya it's generally a good idea to check whether the board is fully functional to avoid issues down the line. Checking everything is probably overkill but you'll want to at least do the DAC/ADCs and whatever additional components you're using, and to leave the other checks for troubleshooting if you run into issues.

## System Check - DACs and ADCs

It's a good idea to check that the board isn't fried before using it. If you have already been able to SSH in, good; however, it is still possible for certain DAC/ADC ports to be broken so it's worth checking.

Since Red Pitaya has two DAC and ADC ports, it's actually possible to do this without any external hardware apart from an SMA-SMA cable. You can do this via CLI or graphically. 

### Using Red Pitaya GUI 

- Type the Red Pitaya's IP in your browser: `10.42.0.98`.
- Connect and SMA-SMA cable between IN 1 and OUT 1
- Go to the 'Oscilloscope' app.
- Go to OUT 1. Set it to a SINE wave at 1 V. Press ON. 
- Now go to IN 1 and click SHOW. 
- You should see a sine wave. To zoom out on the timescale, click the +/- buttons on the circular thing on the bottom right.
- Repeat this for IN 2 and OUT 2. 
- If one of these is broken, you'll need to check whether it's the input or output channel. So try a different combination, like IN 1 and OUT 2, to see which one is broken.

### Using Command Line

This is actually easier/quicker in my opinion, though it doesn't show a nice graph. 

- You can generate and receive sine waves for some combination of inputs and outputs:
```
generate 1 1 1000 sine
acquire 1024 1
```
The syntax for the commands is:
```
generate [channel] [amplitude] [frequency] [waveform]
acquire [number of samples] [acquisition frequency]
```
Interestingly enough the argument for the `acquire` command doesn't actually indicate the channel!

These are the properties:
1 = 125 MS/s (8 ns per sample)
8 = 15.6 MS/s (64 ns per sample)
64 = 1.9 MS/s (~524 ns per sample)

So using 1 gives the fastest possible sampling rate on the board.

## System Check - Voltage Rails

It's a good idea to check whether the voltage rails responsible for delivering power to different parts of the board are functional. 

Red Pitaya has a command for this:
```
monitor -ams
```

Check the following output values:
- Temp: Should be in 0-85C range
- VCCPINT: FPGA core. Should be around .96-1.04 V (target 1.0 V). If it's something like <.90 or >1.10 the logic becomes unstable. 
- VCCPAUX: Auxilary circuits. Should be around 1.71-1.89 V (target 1.8 V).
- VCCDDR: RAM power. Should be around 1.28-1.42 V (target 1.35 V).

## System Check - Software and Calibration

### Calibration Constants

Red Pitaya has a calibration procedure for ensuring whether factory-stored coefficients for voltage offsets and similar things are accurate. If these drift too much your math and PID/locking will be innacurate. 

- Run the following calibration command:
```
calib -r
```
If you got a table full of random integers, congratulations. If the board was blank/corrupted, you'd get a bunch of 1s and 0s and would likely need to re-flash the OS. 

### Xilinx FPGA Driver Manager

This is for checking whether the Xilinx Zynq FPGA manager is registered correctly. Run:
```
dmesg | grep -i "fpga"
```
If you get 'FPGA driver registered' you're all good. Otherwise again, you probably want to re-flash. I can't really imagine this being an issue unless you used Vivado to flash custom gateware. 

### Red Pitaya Service 

In order to run many features Red Pitaya relies on a web server. You can check whether it's active by running:
```
systemctl status redpitaya_nginx
```

The service runs at the OS level so any troubleshooting would involve messing around with Linux service managers etc.

## System Check - Slow IO

Haven't used these yet.

## System Check - Extension Connectors

Haven't used these yet.

# Writing Programs Using PyRPL 

## Installation

PyRPL allows for interfacing with the Red Pitaya using Python. You should install it on your host machine, not the Red Pitaya itself. I'll use a `pip` virtual environment (venv).

Installing the venv:
```
python3 -m venv pyrpl-venv
source pyrpl-venv/bin/activate
```

Installing PyRPL:
```
pip install --upgrade pip
pip install pyrpl==0.9.3.6
```

**Important: version-match the board.** PyRPL isn't just a Python client - the first time it connects, it can try to push a matching server binary + FPGA bitstream onto the Red Pitaya over SSH if it thinks the versions don't match. If your host's PyRPL version is newer than what's already deployed on the board, this reflash attempt is flaky (SSH drops mid-transfer) and afterwards the board is left in a half-updated state where certain FPGA registers just silently read back `0` instead of real values, which shows up later as bizarre `ZeroDivisionError`s deep in unrelated modules.

Check what's already on the board before picking a version:
```
ssh root@10.42.0.98 "ls /root/pyrpl*"
```
Install that exact version in your venv (`pip index versions pyrpl` to see what PyPI has available - at time of writing, `0.9.3.6` is both the latest release and what ships on the board). Don't `pip install pyrpl` blindly and hope for the best.

You may also need to install an older version of Numpy (come back here if you get `np.VisibleDeprecationWarning`):
```
pip install "numpy<2"
```

## Running a Test Script

This repo's `test.py` is a connectivity + sanity check, not just a "does it connect" script. Getting a `Pyrpl(...)` object back doesn't actually prove the board is working - PyRPL can report a successful connection while individual register reads silently return garbage. So the script does two real round-trips through the FPGA:

1. Writes a distinctive value to a hardware register (`scope.decimation`) and reads it back, confirming write/read actually round-trips instead of silently no-opping.
2. Reads live raw samples off both ADC input channels and checks they're not a degenerate constant (all zeros, stuck value), confirming real analog silicon is being sampled rather than a stub/cached response.

Run it with:
```
python3 test.py
```
(Or with the venv unactivated in the current shell: `path/to/pyrpl-venv/bin/python3 test.py`.)

Expected output looks like:
```
INFO:pyrpl.redpitaya:Successfully connected to Redpitaya with hostname 10.42.0.98.
Connected to: 10.42.0.98
PASS: register write/read-back (8192)
PASS: in1 acquired 16384 samples, mean=0.0005 V, std=0.0004 V
PASS: in2 acquired 16384 samples, mean=-0.0005 V, std=0.0004 V

All checks passed -- board is genuinely responding, not just connecting.
```
(Small nonzero mean/std with nothing plugged into the inputs is normal - that's the ADC noise floor.)

### Gotchas I ran into getting this working

- **`Pyrpl(hostname=...)` with no `config=` hangs/crashes.** If you don't pass a `config` name, PyRPL falls into an interactive "pick a config file" prompt that's broken under Python 3 (`raw_input` resolves to a module, not a function, so it throws `TypeError: 'module' object is not callable`). Always pass an explicit `config="some_name"`.
- **PyRPL's `gui=False` kwarg does NOT disable the GUI long-term.** It only suppresses the interactive config-file-selection prompt on first run. Whether PyRPL tries to build Qt widgets on every subsequent run is controlled by a separate `gui` key persisted inside the config YAML (`~/pyrpl_user_dir/config/<name>.yml`, under the `pyrpl:` section) and defaults to `true`. Set it to `false` there once and it sticks:
  ```yaml
  pyrpl:
    gui: false
  ```
- **Default auto-loaded software modules can crash against this board's FPGA image.** By default PyRPL loads `NetworkAnalyzer`, `SpectrumAnalyzer`, `CurveViewer`, `PyrplConfig`, and `Lockbox` in addition to the core hardware managers. On this board/bitstream combo, `NetworkAnalyzer` hits a `ZeroDivisionError` reading a `minbw` register that comes back as `0`. Since none of these are needed for basic I/O, they're disabled by setting `modules: []` in the same config file:
  ```yaml
  pyrpl:
    modules: []
  ```
- **`scope.curve()` / `scope.curve_async()` can hang forever in a headless script.** These use an async future that needs a running Qt or asyncio event loop to resolve, which a plain script doesn't have. Read `scope._rawdata_ch1` / `scope._rawdata_ch2` directly instead - same underlying register read, no future/event-loop machinery involved.
- **Use whichever venv actually matches the board's PyRPL version**, and invoke its Python binary directly (`pyrpl-venv/bin/python3 script.py`) rather than relying on `source pyrpl-venv/bin/activate` inside a one-shot non-interactive shell - activation doesn't always reliably take effect there.

## Controlling IO Using PyRPL

# Reading Input from an External Source 

For this example, we'll read a signal from the ThorLabs PDA100A2 photodiode. 

## Equipment Specs

Red Pitaya STEM 125-14 Gen 2 
    ADC: Max 20 V input in HV setting
    DAC: Max 1 V output 
HeNe Laser 
    Around 3.7 V output 
Gooche and Housego 3200-1214 AOM 
    Center frequency 200 MHz 
    Takes up to 20 W RF power 
ThorLabs PDA100A2 Photodiode 
    Max 10 V RF output
IntraAction Model DE Series Deflection Driver (200 MHz) 
    AM Input: Max 1 V 
    RF Output: ?

## Testing IO 

Before accounting for any scaling factors for the raw voltage reading, we'll first test the output of the photodiode using the Red Pitaya scope app. 

I've set the jumper to HV mode to not destroy the ADC port. Photodiode is set to zero gain.

It appears that the input is working correctly - when using the scope app with HV mode, the input goes from 0 to 1.5 V when the RF signal for driving the AO is turned from 0-10 on the ZS/GM DP2 generator. However, laser is somewhat poorly aligned - it looks like further calibration is necessary.

After some adjustments got a 1st-order diffraction reading of around 3.5 V.

It seems like the OUT 1 to AM Input on the RF box works fine but only delivers power from 0 to 0.8 V. 






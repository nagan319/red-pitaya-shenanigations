# Red Pitaya Shenanigations

## Downloading Software and Connecting to Red Pitaya via SSH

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

Plug in Ethernet. Go to IPv4 configuration. Change to `<Shared>`. Hit `<OK>`. Deactivate and reactivate.

Get device IP and neighbor IPs
```
[I] ~/Downloads❯ nmcli device show enp0s20f0u4 | grep IP4.ADDRESS
[I] ~/Downloads❯ ip neighbor 
```

SSH into Red Pitaya
```
ssh root@10.42.0.98
```
Password `root`

Should get this message 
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

## Setting up SSH for Remote Access

This allows for connecting to the device without having an Ethernet wire attached to the laptop.

More useful for practical applications but does require a router. So I'll do this later after getting some programs to run.

## Hardware Properties and Significance 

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

## Writing Software for Red Pitaya

### General Overview

The software architecture is a pretty minimal Ubuntu 22.04 installation with some additional FPGA utilities. According to the docs,
```
    Linux Kernel - Modified kernel with custom drivers for FPGA communication and peripherals
    System Libraries - Standard Linux libraries plus Red Pitaya-specific APIs
    Applications - Web-based applications, command-line tools, and background services
    FPGA Interface - Drivers and APIs for communicating with the FPGA hardware
```

The recommended dev approach is
```
Access Red Pitaya - Connect via SSH or serial console
Choose Your API - C++ for performance, Python for ease
Develop & Test - Write code, test on device
Deploy - Copy to Red Pitaya or build into package
```
Will need to look at how limited Python is for practical applications and RTIO - not sure how well it is adapted for the FPGA libraries.

Not sure about what environments are suggested for the develop & test / deploy segments.

It's also possible to directly modify Red Pitaya at the OS level (custom Linux kernel etc.)  but this is probably not necessary for our purposes.

### Writing Some Code

I'll use Python to get some quick tests working. But C++ is probably better for anything hard. I imagine Python would lag if registers need to be rapidly reallocated or something. 

First, we can test the signal I/O for the `IN 1` and `OUT 1` ports. I've connected them using an SMA cable.

Running the following code in the command line:
```
root@rp-f0f789:~# generate 1 1.0 1250000 sine
root@rp-f0f789:~# acquire 1024 1
```
This generates a 1.0 V, 1.25 MHz sine wave on OUT 1. IN 1 then 'acquires' 1024 samples. These integers represent the voltage level.

```
   2475       7
   2273       5
   2050      10
   1818       0
   1579       0
   1321       9
   1102      -4
    832       0
    575       2
    330       3
     74       1
   -191      -2
   -438       1
   -703      -2
   -962       0
  -1204      -2
```
The left number is what's being input to channel one (remember it's 14 bits so the range is from around -8000 to 8000) and the right side is channel 2, which looks like some ground noise/interference. 

Interestingly enough the argument for the `acquire` command doesn't actually indicate the channel!

These are the properties:
1 = 125 MS/s (8 ns per sample)
8 = 15.6 MS/s (64 ns per sample)
64 = 1.9 MS/s (~524 ns per sample)

So using 1 gives the fastest possible sampling rate on the board.

Using a higher number leads to values changing a lot faster, since (in this case) only every 64 inputs are sampled:
```
root@rp-f0f789:~# acquire 64 64 
    154      -7
  -3258      -4
   4033      10
  -1858       3
  -1640       5
   3977       0
  -3415       1
    372       1
   2934       3
  -4107      -2
```

```
[I] ~❯ ip link show
211: enp0s20f0u4: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 00:e0:4c:68:04:63 brd ff:ff:ff:ff:ff:ff
```
This is the correct one because it's `enp` (ethernet) and `UP`.
 ```
 [I] ~❯ ip neighbor show dev enp0s20f0u4
10.42.0.98 lladdr 00:26:32:f0:f7:89 REACHABLE 
 ```

Typing `10.42.0.98` in the browser we get a nice GUI. It has apps for scopes, PID and other stuff.




# Locking Laser Intensity using Red Pitaya FPGA, AOM and RF Amplifier

If you're interested in running a similar setup, read this first. It describes considerations when setting up your Red Pitaya as well as the structure of the code and underlying principles of the PID loop.

## Physical Setup 

I'll describe the setup I used to achieve laser intensity stabilization. Yours may or may not require similar parameters.

Equipment used:
- Red Pitaya (STEMLab 125-14)
- Laser: Weld Lab HeNe laser
- IntraAction Model DE Deflection Driver (RF amplifier)
- ThorLabs PDA100A2 Photodiode 
- Gooch & Housego 3200-1214 AOM
- Two lenses for laser position calibration

The setup is connected in the following manner:

```
Red Pitaya IN 1 <-- photodiode 
Red Pitaya OUT 1 --> RF amp AM input    |     RF amp RF output --> AOM 
```

It's important that your Red Pitaya inputs are configured to the `HV` setting. This requires moving the little black squares on the pins to the right position, near the printed letters `HV`. 

## Software Setup

In order to deploy code, I SSH into the Red Pitaya over Ethernet. 

## Calibrating Physical Parameters 

Before running any scripts, I decided it's a good idea to check system constants to get a feel for what the input/output levels should be. Of course, it's a good idea to see the maximum allowed range of the equipment before setting anything to max output voltage.

To run these tests, I'm using the Red Pitaya web interface. Mine is at `http://10.42.0.98/`, but yours might be different depending on the IP address.

Some good things to check:
- Input level range: I turned the RF driver to its maximum output setting and tracked. Using the scope app while making sure input attenuation is `HV` and filter is `ON` (to adjust for fall-off in the ADC components) I recorder around 3.5 V at the maximum.
- Output level range: Now that the maximum output capacity for the RF box has been recorder, I turn it back to zero and check the range if controlling using `OUT 1`. I read that my RF amp happens to not like negative signal or DC, and takes in voltage from 0 to 1V. An important detail here is to use 50 ohm and not Hi-Z impedance. To test, I outputted a sine wave with 0.5V amplitude and 0.5V offset and got a range of 0 to 3V for the input, which seems reasonable.





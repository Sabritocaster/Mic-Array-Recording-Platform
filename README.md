# Mic Array Recording Platform

A macOS program for recording vehicle sounds with two small 4-microphone arrays, one at a time or both together. It shows the live sound direction of each array, guides you through a measurement plan and saves raw audio with metadata.

| Array | Connection | Recorded at |
|---|---|---|
| DIY array: ESP32-WROOM-32 + 4× INMP441 | USB serial | 10 kHz |
| ReSpeaker USB Mic Array v3.1 | USB audio (16 kHz) | 10 kHz, converted by the program |

The DIY array uses the firmware from [acoustic-drone-doa](https://github.com/Sabritocaster/acoustic-drone-doa), which also describes the wiring and calibration.

**Status:** The DIY array was tested with the real board. The ReSpeaker input has only been tested with a simulated device so far.

## Installation

You need a Mac, an internet connection for the first start, and Python 3.11–3.14 ([python.org](https://www.python.org/downloads/macos/)).

1. Download this repository (**Code > Download ZIP**) and unpack it.
2. Open Terminal, type `bash ` with a space at the end, drag `start.command` into the window and press Enter. The first start installs the Python packages.
3. If macOS asks for microphone access, choose **Allow**. If it did not ask and the ReSpeaker panel says "Only silence arrives", enable Terminal under System Settings > Privacy & Security > Microphone and restart the program.

To try the program without hardware, add ` --simulate` to the end of the same command.

## Starting the program

1. Connect the arrays by USB.
2. Double-click `start.command`. If macOS blocks it, choose **Open Anyway** once under System Settings > Privacy & Security, or use the `bash` method above.
3. Keep the Terminal window open. Closing it also closes the program.

## Before going outdoors

- [ ] Both arrays say **Connected**, and the level bars of all four microphones move.
- [ ] The ReSpeaker panel does not say "has only 1 input channel(s)". If it does, the board has the 1-channel firmware. Raw recording needs `6_channels_firmware.bin`, and Seeed recommends installing it from Linux ([instructions](https://wiki.seeedstudio.com/ReSpeaker_Mic_Array_v2.0/)).
- [ ] With white noise playing on a phone at 0° and then at 90°, both arrays show the right direction. Correct a constant error with **Settings > Use current direction**. If the angle changes in the wrong direction, the channel order is wrong: change the ReSpeaker channels M1–M4 in **Settings**.
- [ ] A short **Free / pilot test** recording was made and played back.

On the ReSpeaker, 0° is the side of raw microphone 4. This comes from the [ODAS configuration](https://github.com/introlab/odas/blob/master/config/odaslive/respeaker_usb_4_mic_array.cfg) for board v2.0 and was not measured on v3.1. Find the direction with a phone and mark it on the board.

## Recording

1. Choose the main folder with **Choose folder…** and create a session with **New session…** (place, weather, ground surface, vehicles).
2. Select a scenario on the left, or double-click a row in the **Plan** tab. After each recording, the program moves on to the next missing item.
3. Press **Record** (⌘R). With both arrays, there are 5 seconds for a clap, then the measurement, then 5 seconds for a second clap. Clap at the same distance from both arrays and in view of the camera. The program uses the claps to find the time offset and clock drift between the arrays.
4. In circular and pass-by runs, press **Mark** (⌘K) when the vehicle passes a ground marker and **Finish** (⌘E) at the end.
5. Look at the **Check** column. If it does not say "OK", listen to the recording and use **Record again…** if needed.

Deleting and recording again both ask for confirmation, and the files go to the Trash. When you record again, the old recording is removed only after the new one has been saved.

**Array placement:** Put the arrays side by side for the static, circular and two-vehicle scenarios. For pass-by runs and the distance test, place them 5 m apart with their 0° marks facing the same way.

## Measurement plan

The built-in plan is for two cars and one motorcycle. Every setup is recorded three times in a row, except ambient noise. The cars are recorded at idle, 2000 rpm and 3000 rpm. The motorcycle has no rpm display, so the plan only includes it at idle. **Revved, rpm unknown** can be selected by hand.

| Scenario | Recordings |
|---|---|
| Static, cars: 2 × 8 angles × 2 distances (5, 10 m) × 3 engine speeds × 3 repeats | 288 |
| Static, motorcycle: 8 angles × 2 distances × 3 repeats | 48 |
| Two-array distance test, cars: 2 × 3 distances (5, 10, 20 m) × 3 engine speeds × 3 repeats | 54 |
| Two-array distance test, motorcycle: 3 distances × 3 repeats | 9 |
| Circle around the array: 3 vehicles × 2 directions × 3 repeats (3 laps each) | 18 |
| Straight pass-by: 3 vehicles × 2 speeds × 2 directions × 3 repeats | 36 |
| Two vehicles together: 3 pairs × 3 separations × 3 repeats (idle) | 27 |
| Ambient noise: 60 s at the start and end of the session | 2 |
| **Total** | **482** |

The plan is defined in `recorder_app/plan.py`.

## Files

```
<main folder>/<date>_<session>/
  session.json, recordings.csv
  <time>_static_car1_5m_az045_2000rpm_r1/
    take.json                    conditions, marks, claps, problems
    ..._diy_4ch.wav + .json      four raw channels in one file (use this for direction finding)
    ..._diy_M1.wav … M4.wav      one file per microphone
    ..._diy_mix.wav              average of the four microphones, mono (for listening)
    ..._respeaker_...            the same files for the ReSpeaker
```

- **Direction finding needs the `4ch` file.** The mix no longer contains the time differences between the microphones.
- **Phases:** The `phases` field in the JSON file gives the sample numbers of the claps and the measurement.
- **Lost audio:** Lost packets from the DIY array are filled with zeros and listed under `gaps`.
- **Angles:** 0° is the front of the array. Angles increase clockwise, seen from above.
- **Offline analysis:** The tools in `acoustic-drone-doa/host/tools/` can open the `4ch` files. `offline_doa.py` uses the DIY array geometry, so its angles are wrong for ReSpeaker files.

## Configuration and code

`config.yaml` holds the microphone positions, frequency band, recording rate and clap time. The positions of the DIY array were measured on one specific build. If you build your own or calibrate again, replace `mics` and `channel_delay_samples`.

Set `record_rate: 16000` to keep the ReSpeaker's original rate. At 10 kHz, sound above about 4.5 kHz is not recorded.

`recorder_app/receiver.py` and `recorder_app/doa.py` are unmodified copies from acoustic-drone-doa.

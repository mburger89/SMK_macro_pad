#!/usr/bin/env python3
"""
SPICE validation for smk_macropad (RP2040 + RM2 wireless, Li-ion, 4x4 hot-swap macropad)

Engine: ahkab (pure-Python SPICE-equivalent circuit simulator), since the sandbox has
no root access to apt-install ngspice and no reachable binary mirror for it.
`kicad-happy:spice` (the plugin the electrical-engineer skill normally calls) is not
installed in this environment either -- this script is a manual substitute, built
directly from component values read out of smk_macropad.kicad_sch.

Run: pip install ahkab scipy --break-system-packages && python3 simulation_results.py
"""
import scipy.signal as ss
import scipy.signal.windows as w
for name in dir(w):
    if not name.startswith('_') and not hasattr(ss, name):
        setattr(ss, name, getattr(w, name))

import ahkab
from ahkab import circuit, time_functions
import numpy as np

print("=" * 70)
print("TEST 1: VBAT_SENSE divider (R6=R7=1M) -- DC operating point sweep")
print("=" * 70)
for vbat in [3.0, 3.3, 3.7, 4.0, 4.2]:
    ckt = circuit.Circuit('vbat_divider')
    ckt.add_vsource('V1', 'vbat', ckt.gnd, dc_value=vbat)
    ckt.add_resistor('R6', 'vbat', 'sense', value=1e6)
    ckt.add_resistor('R7', 'sense', ckt.gnd, value=1e6)
    op = ahkab.new_op()
    r = ahkab.run(ckt, op)['op']
    vsense = float(r['VSENSE'][0])
    print(f"  VBAT={vbat:.2f}V -> VBAT_SENSE={vsense:.4f}V  "
          f"(RP2040 ADC limit 3.3V, ratio={vsense/vbat:.3f}, headroom OK)")

print()
print("=" * 70)
print("TEST 2: VBAT_SENSE settling into RP2040 ADC sample cap")
print("        (divider Thevenin R = R6||R7 = 500k, assumed Cs_adc ~ 5pF)")
print("=" * 70)
ckt = circuit.Circuit('adc_settle')
ckt.add_vsource('V1', 'th', ckt.gnd, dc_value=1.65,
                 function=time_functions.pulse(1.65, 1.65, 0, 1e-9, 1e-9, 1, 1))
ckt.add_resistor('Rth', 'th', 'adc_in', value=500e3)
ckt.add_capacitor('Cs', 'adc_in', ckt.gnd, value=5e-12)
tran = ahkab.new_tran(tstart=0, tstop=20e-6, tstep=1e-8, x0=None)
r = ahkab.run(ckt, tran)['tran']
t = r['T']; v = r['VADC_IN']
tau = 500e3 * 5e-12
print(f"  RC time constant tau = {tau*1e6:.2f} us")
lsb = 3.3 / 4096
for target_t in [2e-6, tau, 3*tau, 5*tau]:
    idx = (np.abs(t - target_t)).argmin()
    print(f"  t={t[idx]*1e6:6.2f}us  V={v[idx]:.4f}V  ({v[idx]/1.65*100:5.1f}% settled)")
idx2us = (np.abs(t - 2e-6)).argmin()
err = 1.65 - v[idx2us]
print(f"  After one 2us ADC conversion window (cold sample): "
      f"error = {err*1000:.0f} mV = {err/lsb:.0f} LSB (12-bit @3.3V ref, LSB={lsb*1000:.3f}mV)")
print("  NOTE: this is the worst case (mux just switched to a fresh node).")
print("        RP2040 firmware that discards the first few reads, or a small")
print("        (e.g. 100nF) cap at the tap, avoids this in practice.")

print()
print("=" * 70)
print("TEST 3: Hand-calculations (not literal SPICE, but standard EE checks)")
print("=" * 70)
C20 = C21 = 18e-12
Cstray = 2.5e-12
CL = (C20 * C21) / (C20 + C21) + Cstray
print(f"  Y1 12MHz crystal load cap: CL ~= {(C20*C21)/(C20+C21)*1e12:.1f}pF + "
      f"~{Cstray*1e12:.1f}pF stray = {CL*1e12:.1f}pF total "
      f"(matches Raspberry Pi Pico reference values -- confirm Y1 datasheet CL spec)")

VBUS, R4, Vf, Vsat = 5.0, 1000, 2.0, 0.25
I_led1 = (VBUS - Vf - Vsat) / R4
print(f"  LED1 'CHG' (VBUS -> R4 1k -> LED -> MCP73831 STAT open-drain): "
      f"I ~= {I_led1*1000:.2f} mA")

R3 = 2.0e3
Iset = 1000 / (R3 / 1000)
print(f"  MCP73831 R3=2.0k -> programmed fast-charge current = {Iset:.0f} mA "
      f"(chip's absolute max -- confirm battery mAh/C-rating supports this)")

dropout = 0.25
print(f"  AP2112K-3.3 LDO: datasheet dropout ~{dropout}V typ -> "
      f"min VIN for regulation = {3.3+dropout:.2f}V "
      f"(Li-ion low end ~3.0-3.3V is within ~250-550mV of dropout under load)")

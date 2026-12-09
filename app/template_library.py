"""Ready-made templates for common parts, in the user's language, in the same form as an exported template file.
The drawings look for their values under the German and the English field names, so they fit either way."""
from .drawing_examples import EXAMPLES


def _f(name: str, unit: str = "", options: str = "") -> str:
    return f"{name}{f' [{unit}]' if unit else ''}{': ' + options if options else ''}"


def library(_) -> list[dict]:
    """_ is the translator of the user's language."""
    def tpl(name, fields, pattern, category, drawing="", description=""):
        return {"name": name, "fields": "\n".join(fields), "pattern": pattern, "drawing": EXAMPLES.get(drawing, ""),
                "data": {"kind": "thing", "category": category, "description": description}}

    def p(*names):                                   # "{Value} {Power}"
        return " ".join("{" + n + "}" for n in names)

    electronics = _("Electronics")
    out = [
        tpl(_("Resistor"), [_f(_("Value"), "Ω", "10 | 100 | 220 | 330 | 470 | 1k | 2.2k | 4.7k | 10k | 22k | 47k | 100k | 1M | …"),
                            _f(_("Tolerance"), "", "1 % | 5 %"), _f(_("Power"), "W", "1/8 | 1/4 | 1/2 | 1 | 2 | 5"),
                            _f(_("Material"), "", f"{_('Carbon')} | {_('Metal film')} | {_('Wire wound')}"),
                            _f(_("Package"), "", "THT | 0402 | 0603 | 0805 | 1206")],
            f"{_('Resistor')} {p(_('Value'), _('Power'), _('Package'))}", _("Resistors"), "Resistor, 4 bands"),
        tpl(_("Potentiometer"), [_f(_("Resistance"), "Ω", "1k | 5k | 10k | 50k | 100k | 500k | 1M | …"),
                                 _f(_("Curve"), "", "A (log) | B (lin) | C (rev log) | W"),
                                 _f(_("Diameter"), "mm", "9 | 16 | 24"),
                                 _f(_("Shaft"), "", f"{_('straight')} | {_('knurled')} | D"),
                                 _f(_("Mounting"), "", f"{_('PCB (straight)')} | {_('PCB (angled)')} | {_('Solder lug')}"),
                                 _f(_("Channels"), "", "Mono | Stereo")],
            f"{_('Potentiometer')} {p(_('Diameter'), _('Resistance'), _('Curve'))}", _("Potentiometers"), "Potentiometer (B10K)"),
        tpl(_("Ceramic capacitor"), [_f(_("Capacitance"), "F", "10p | 22p | 100p | 1n | 10n | 100n | 1µ | …"),
                                     _f(_("Voltage"), "V", "16 | 25 | 50 | 100 | …"), _f(_("Dielectric"), "", "C0G | X7R | X5R | Y5V"),
                                     _f(_("Package"), "", "THT | 0402 | 0603 | 0805 | 1206")],
            f"{_('Ceramic capacitor')} {p(_('Capacitance'), _('Voltage'), _('Package'))}", _("Capacitors"), "Ceramic capacitor (104)"),
        tpl(_("Film capacitor"), [_f(_("Capacitance"), "F", "1n | 10n | 47n | 100n | 220n | 470n | 1µ | …"),
                                  _f(_("Voltage"), "V", "63 | 100 | 250 | 400 | 630 | …"), _f(_("Tolerance"), "", "5 % | 10 % | 20 %"),
                                  _f(_("Kind"), "", "MKS | MKT | MKP | X2"), _f(_("Pitch"), "mm", "5 | 7.5 | 10 | 15 | 22.5")],
            f"{_('Film capacitor')} {p(_('Capacitance'), _('Voltage'), _('Kind'))}", _("Capacitors"), "Film capacitor (104J)"),
        tpl(_("Electrolytic capacitor"), [_f(_("Capacitance"), "F", "1µ | 4.7µ | 10µ | 47µ | 100µ | 220µ | 470µ | 1000µ | 2200µ | …"),
                                          _f(_("Voltage"), "V", "6.3 | 10 | 16 | 25 | 35 | 50 | 63 | 100 | …"),
                                          _f(_("Diameter"), "mm", "5 | 6.3 | 8 | 10 | 12.5 | 16"), _f(_("Temperature"), "°C", "85 | 105")],
            f"{_('Electrolytic capacitor')} {p(_('Capacitance'), _('Voltage'))}", _("Capacitors"), "Electrolytic capacitor"),
        tpl(_("LED"), [_f(_("Colour"), "", f"{_('red')} | {_('green')} | {_('blue')} | {_('yellow')} | {_('orange')} | {_('white')} | {_('warm white')} | RGB | …"),
                       _f(_("Diameter"), "mm", "3 | 5 | 10"), _f(_("Forward voltage"), "V", "…"), _f(_("Current"), "A", "…"),
                       _f(_("Package"), "", "THT | 0603 | 0805 | 5050")],
            f"LED {p(_('Diameter'), _('Colour'))}", _("LEDs"), "LED"),
        tpl(_("Diode"), [_f(_("Type"), "", "1N4148 | 1N4007 | 1N5819 | 1N5822 | BAT85 | …"),
                         _f(_("Kind"), "", f"{_('Signal')} | {_('Rectifier')} | Schottky | Zener"),
                         _f(_("Voltage"), "V", "…"), _f(_("Current"), "A", "…"), _f(_("Package"), "", "DO-35 | DO-41 | DO-201 | SOD-123 | SMA")],
            f"{_('Diode')} {p(_('Type'))}", _("Diodes"), "Diode"),
        tpl(_("Transistor"), [_f(_("Type"), "", "BC547 | BC557 | 2N2222 | 2N3904 | 2N3906 | IRF540 | IRLZ44N | TIP120 | …"),
                              _f(_("Kind"), "", "NPN | PNP | N-MOSFET | P-MOSFET | Darlington"),
                              _f(_("Package"), "", "TO-92 | TO-220 | SOT-23 | TO-247")],
            f"{_('Transistor')} {p(_('Type'), _('Kind'))}", _("Transistors"), "Transistor (TO-92, TO-220)"),
        tpl(_("IC"), [_f(_("Type"), "", "NE555 | LM358 | TL072 | 74HC595 | ATmega328P | LM7805 | …"),
                      _f(_("Function"), "", f"{_('Timer')} | {_('Op-amp')} | {_('Logic')} | {_('Microcontroller')} | {_('Voltage regulator')} | …"),
                      _f(_("Package"), "", "DIP-8 | DIP-14 | DIP-16 | DIP-28 | SOIC-8 | SOIC-16 | TO-220")],
            f"{p(_('Type'))} {p(_('Package'))}", _("ICs"), "IC (DIP)"),
        tpl(_("Crystal"), [_f(_("Frequency"), "Hz", "32.768k | 4M | 8M | 12M | 16M | 20M | 25M | …"),
                           _f(_("Package"), "", "HC-49 | HC-49/S | SMD")],
            f"{_('Crystal')} {p(_('Frequency'))}", _("Crystals"), "Crystal"),
        tpl(_("Inductor"), [_f(_("Inductance"), "H", "1µ | 10µ | 22µ | 47µ | 100µ | 1m | …"), _f(_("Current"), "A", "…"),
                            _f(_("Package"), "", "THT | SMD")],
            f"{_('Inductor')} {p(_('Inductance'), _('Current'))}", _("Inductors")),
    ]
    for t in out:
        t["group"] = electronics
    return out

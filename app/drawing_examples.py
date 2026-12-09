"""Ready-made drawings for the template editor. Each looks for its value under several usual field names,
so it fits templates in German or English without changes."""

RESISTOR_4 = '''{# Resistor, 4 bands: two digits, multiplier, tolerance #}
{% set colors = ["#111111", "#8b4513", "#e53935", "#fb8c00", "#fdd835", "#43a047", "#1e88e5", "#8e24aa", "#9e9e9e", "#fafafa"] %}
{% set small = {-1: "#d4af37", -2: "#c0c0c0"} %}
{% set tolerance = {"1%": "#8b4513", "2%": "#e53935", "5%": "#d4af37", "10%": "#c0c0c0"} %}
{% set ohm = value("Wert", "Widerstand", "Resistance", "Value") %}
{% set d = digits(ohm, 2) %}
<svg viewBox="0 0 160 62">
  <line x1="0" y1="25" x2="160" y2="25" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="35" y="10" width="90" height="30" rx="12" fill="#e6d3a3"/>
  {% if d %}
  <rect x="48" y="10" width="7" height="30" fill="{{ colors[d.digits[0]] }}"/>
  <rect x="61" y="10" width="7" height="30" fill="{{ colors[d.digits[1]] }}"/>
  <rect x="74" y="10" width="7" height="30" fill="{{ colors[d.exponent] if 0 <= d.exponent <= 9 else small.get(d.exponent, '#000') }}"/>
  {% set tol = tolerance.get(text("Toleranz", "Tolerance")|replace(" ", "")) %}
  {% if tol %}<rect x="106" y="10" width="7" height="30" fill="{{ tol }}"/>{% endif %}
  <text x="80" y="58" font-family="sans-serif" font-size="12" fill="#cccccc" text-anchor="middle">{{ si(ohm, "Ω") }}</text>
  {% else %}
  <text x="80" y="58" font-family="sans-serif" font-size="12" fill="#cccccc" text-anchor="middle">?</text>
  {% endif %}
</svg>'''

RESISTOR_5 = '''{# Resistor, 5 bands (metal film): three digits, multiplier, tolerance #}
{% set colors = ["#111111", "#8b4513", "#e53935", "#fb8c00", "#fdd835", "#43a047", "#1e88e5", "#8e24aa", "#9e9e9e", "#fafafa"] %}
{% set small = {-1: "#d4af37", -2: "#c0c0c0"} %}
{% set tolerance = {"0.5%": "#43a047", "1%": "#8b4513", "2%": "#e53935", "5%": "#d4af37"} %}
{% set ohm = value("Wert", "Widerstand", "Resistance", "Value") %}
{% set d = digits(ohm, 3) %}
<svg viewBox="0 0 160 62">
  <line x1="0" y1="25" x2="160" y2="25" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="35" y="10" width="90" height="30" rx="12" fill="#8fb8de"/>
  {% if d %}
  {% for n in d.digits %}<rect x="{{ 46 + loop.index0 * 11 }}" y="10" width="6" height="30" fill="{{ colors[n] }}"/>{% endfor %}
  <rect x="79" y="10" width="6" height="30" fill="{{ colors[d.exponent] if 0 <= d.exponent <= 9 else small.get(d.exponent, '#000') }}"/>
  {% set tol = tolerance.get(text("Toleranz", "Tolerance")|replace(" ", "")|replace(",", ".")) %}
  <rect x="108" y="10" width="6" height="30" fill="{{ tol or '#8b4513' }}"/>
  {% endif %}
  <text x="80" y="58" font-family="sans-serif" font-size="12" fill="#cccccc" text-anchor="middle">{{ si(ohm, "Ω") if ohm else "?" }}</text>
</svg>'''

SMD_RESISTOR = '''{# SMD resistor: three-digit code (220 Ω -> 221), below 10 Ω with R as decimal point (4.7 Ω -> 4R7) #}
{% set ohm = value("Wert", "Widerstand", "Resistance", "Value") %}
{% set code = (rkm(ohm) if ohm < 10 else digits(ohm, 2).code) if ohm else "?" %}
<svg viewBox="0 0 120 70">
  <rect x="10" y="12" width="100" height="46" rx="3" fill="#c9c9c9"/>
  <rect x="24" y="12" width="72" height="46" fill="#1b1b1b"/>
  <text x="60" y="44" font-family="monospace" font-size="22" fill="#f2f2f2" text-anchor="middle">{{ code }}</text>
</svg>'''

CERAMIC_CAPACITOR = '''{# Ceramic capacitor: code in picofarad, two digits and the number of zeros (100 nF -> 104, 10 nF -> 103) #}
{% set farad = value("Kapazität", "Wert", "Capacitance", "Value") %}
{% set pf = farad * 1e12 if farad else none %}
{% set code = (digits(pf, 2).code if pf >= 10 else si(farad)) if pf else "?" %}
<svg viewBox="0 0 120 110">
  <line x1="48" y1="70" x2="44" y2="108" stroke="#b0b0b0" stroke-width="3"/>
  <line x1="72" y1="70" x2="76" y2="108" stroke="#b0b0b0" stroke-width="3"/>
  <ellipse cx="60" cy="42" rx="40" ry="34" fill="#d9822b"/>
  <text x="60" y="50" font-family="sans-serif" font-size="22" font-weight="bold" fill="#3b2208" text-anchor="middle">{{ code }}</text>
</svg>'''

ELECTROLYTIC_CAPACITOR = '''{# Electrolytic capacitor: capacity and voltage on the sleeve, stripe at the minus side #}
{% set farad = value("Kapazität", "Wert", "Capacitance", "Value") %}
{% set volt = text("Spannung", "Voltage") %}
<svg viewBox="0 0 120 140">
  <line x1="48" y1="110" x2="48" y2="138" stroke="#b0b0b0" stroke-width="3"/>
  <line x1="72" y1="110" x2="72" y2="138" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="25" y="8" width="70" height="104" rx="8" fill="#1f4e8c"/>
  <rect x="76" y="8" width="14" height="104" fill="#c8d4e4"/>
  {% for y in [26, 50, 74, 98] %}<rect x="80" y="{{ y }}" width="6" height="3" fill="#1f4e8c"/>{% endfor %}
  <text x="50" y="52" font-family="sans-serif" font-size="15" fill="#ffffff" text-anchor="middle">{{ si(farad, "F") if farad else "?" }}</text>
  <text x="50" y="74" font-family="sans-serif" font-size="13" fill="#ffffff" text-anchor="middle">{{ volt }}</text>
</svg>'''

POTENTIOMETER = '''{# Potentiometer seen from the front: taper letter and value as printed (B10K), size after the diameter #}
{% set ohm = value("Widerstand", "Wert", "Resistance", "Value") %}
{% set taper = text("Kurve", "Taper")[:1]|upper %}
{% set metre = value("Durchmesser", "Diameter") %}
{% set mm = metre * 1000 if metre else 16 %}
{% set r = [[mm * 2.2, 18]|max, 56]|min %}
<svg viewBox="0 0 140 150">
  <rect x="{{ 70 - r }}" y="{{ 60 - r }}" width="{{ 2 * r }}" height="{{ 2 * r }}" rx="6" fill="#6d6d6d"/>
  <circle cx="70" cy="60" r="{{ r * 0.9 }}" fill="#8a8a8a"/>
  <circle cx="70" cy="60" r="{{ r * 0.42 }}" fill="#c9a24a"/>
  <circle cx="70" cy="60" r="{{ r * 0.28 }}" fill="#b0b0b0"/>
  <text x="70" y="{{ 60 + r + 22 }}" font-family="monospace" font-size="18" fill="#eeeeee" text-anchor="middle">{{ taper }}{{ si(ohm, "", 3)|upper if ohm else "?" }}</text>
  <text x="70" y="{{ 60 + r + 40 }}" font-family="sans-serif" font-size="12" fill="#aaaaaa" text-anchor="middle">{{ mm|round(1) }} mm</text>
</svg>'''

LED = '''{# LED in its colour (field Farbe / Color) #}
{% set colors = {"rot": "#e53935", "red": "#e53935", "grün": "#43a047", "green": "#43a047", "blau": "#1e88e5",
                 "blue": "#1e88e5", "gelb": "#fdd835", "yellow": "#fdd835", "orange": "#fb8c00", "weiß": "#f5f5f5",
                 "white": "#f5f5f5", "warmweiß": "#ffe0a3", "uv": "#8e24aa", "ir": "#5d4037"} %}
{% set color = colors.get(text("Farbe", "Color", "Colour")|lower|trim, "#bdbdbd") %}
<svg viewBox="0 0 100 150">
  <line x1="40" y1="96" x2="40" y2="148" stroke="#b0b0b0" stroke-width="3"/>
  <line x1="60" y1="96" x2="60" y2="140" stroke="#b0b0b0" stroke-width="3"/>
  <path d="M25 96 V40 A25 25 0 0 1 75 40 V96 Z" fill="{{ color }}" fill-opacity="0.85"/>
  <rect x="20" y="92" width="60" height="8" rx="2" fill="{{ color }}"/>
</svg>'''

EXAMPLES = {
    "Resistor, 4 bands": RESISTOR_4,
    "Resistor, 5 bands": RESISTOR_5,
    "SMD resistor (221)": SMD_RESISTOR,
    "Ceramic capacitor (104)": CERAMIC_CAPACITOR,
    "Electrolytic capacitor": ELECTROLYTIC_CAPACITOR,
    "Potentiometer (B10K)": POTENTIOMETER,
    "LED": LED,
}

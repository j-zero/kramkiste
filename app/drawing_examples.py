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

FILM_CAPACITOR = '''{# Film capacitor (box type): code in picofarad with tolerance letter (100 nF 5 % -> 104J) and voltage #}
{% set farad = value("Kapazität", "Wert", "Capacitance", "Value") %}
{% set pf = farad * 1e12 if farad else none %}
{% set letters = {"1%": "F", "2%": "G", "5%": "J", "10%": "K", "20%": "M"} %}
{% set letter = letters.get(text("Toleranz", "Tolerance")|replace(" ", ""), "") %}
{% set volt = value("Spannung", "Voltage") %}
<svg viewBox="0 0 140 120">
  <line x1="50" y1="80" x2="50" y2="118" stroke="#b0b0b0" stroke-width="3"/>
  <line x1="90" y1="80" x2="90" y2="118" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="15" y="10" width="110" height="74" rx="5" fill="#c0392b"/>
  <text x="70" y="42" font-family="sans-serif" font-size="20" font-weight="bold" fill="#ffffff" text-anchor="middle">{{ (digits(pf, 2).code if pf >= 10 else si(farad, "F")) if pf else "?" }}{{ letter }}</text>
  <text x="70" y="66" font-family="sans-serif" font-size="14" fill="#ffffff" text-anchor="middle">{{ (volt|round|int ~ "V") if volt else text("Typ", "Type") }}</text>
</svg>'''

DIODE = '''{# Diode: glass body for small signal diodes, black body otherwise; the band marks the cathode #}
{% set part = text("Typ", "Bezeichnung", "Part number", "Type") %}
{% set glass = "4148" in part or "Signal" in text("Art", "Kind") %}
<svg viewBox="0 0 170 60">
  <line x1="0" y1="25" x2="170" y2="25" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="45" y="12" width="80" height="26" rx="5" fill="{{ '#d98b6a' if glass else '#222222' }}" fill-opacity="{{ 0.75 if glass else 1 }}"/>
  <rect x="108" y="12" width="8" height="26" fill="{{ '#222222' if glass else '#d0d0d0' }}"/>
  <text x="85" y="56" font-family="monospace" font-size="12" fill="#cccccc" text-anchor="middle">{{ part or "?" }}</text>
</svg>'''

TRANSISTOR = '''{# Transistor in its package: TO-220 with metal tab, otherwise TO-92 #}
{% set part = text("Typ", "Bezeichnung", "Part number", "Type") %}
{% set package = text("Gehäuse", "Package")|upper %}
<svg viewBox="0 0 120 150">
  {% if "220" in package %}
  <rect x="30" y="4" width="60" height="44" rx="3" fill="#a9a9a9"/>
  <circle cx="60" cy="24" r="8" fill="#1e1e1e"/>
  <rect x="26" y="44" width="68" height="54" rx="2" fill="#222222"/>
  {% for x in [42, 60, 78] %}<rect x="{{ x - 3 }}" y="98" width="6" height="48" fill="#b0b0b0"/>{% endfor %}
  <text x="60" y="76" font-family="monospace" font-size="11" fill="#eeeeee" text-anchor="middle">{{ part }}</text>
  {% else %}
  <path d="M30 70 V30 A30 30 0 0 1 90 30 V70 Z" fill="#222222"/>
  {% for x in [45, 60, 75] %}<rect x="{{ x - 2 }}" y="70" width="4" height="74" fill="#b0b0b0"/>{% endfor %}
  <text x="60" y="48" font-family="monospace" font-size="11" fill="#eeeeee" text-anchor="middle">{{ part }}</text>
  {% endif %}
</svg>'''

IC_DIP = '''{# IC in a DIP package: as many pins as the package says (DIP-8, DIP-14 ...), notch and part number #}
{% set part = text("Typ", "Bezeichnung", "Part number", "Type") %}
{% set package = text("Gehäuse", "Package") %}
{% set found = package|replace("-", " ")|replace("DIP", " ")|replace("SOIC", " ")|trim %}
{% set pins = found|int if found|int > 3 else 8 %}
{% set side = (pins / 2)|int %}
{% set width = side * 20 + 20 %}
<svg viewBox="0 0 {{ width + 20 }} 110">
  {% for n in range(side) %}
  <rect x="{{ 26 + n * 20 }}" y="6" width="8" height="18" fill="#b0b0b0"/>
  <rect x="{{ 26 + n * 20 }}" y="86" width="8" height="18" fill="#b0b0b0"/>
  {% endfor %}
  <rect x="10" y="22" width="{{ width }}" height="66" rx="4" fill="#222222"/>
  <path d="M10 46 A9 9 0 0 1 10 64" fill="#3a3a3a"/>
  <text x="{{ 10 + width / 2 }}" y="60" font-family="monospace" font-size="15" fill="#eeeeee" text-anchor="middle">{{ part or "?" }}</text>
</svg>'''

CRYSTAL = '''{# Crystal (HC-49): metal can with the frequency #}
{% set hz = value("Frequenz", "Frequency") %}
<svg viewBox="0 0 140 110">
  <line x1="50" y1="78" x2="50" y2="108" stroke="#b0b0b0" stroke-width="3"/>
  <line x1="90" y1="78" x2="90" y2="108" stroke="#b0b0b0" stroke-width="3"/>
  <rect x="10" y="10" width="120" height="70" rx="34" fill="#c8c8c8"/>
  <rect x="16" y="16" width="108" height="58" rx="28" fill="#dedede"/>
  <text x="70" y="51" font-family="sans-serif" font-size="17" font-weight="bold" fill="#333333" text-anchor="middle">{{ si(hz, "Hz", 6) if hz else "?" }}</text>
</svg>'''

EXAMPLES = {
    "Resistor, 4 bands": RESISTOR_4,
    "Resistor, 5 bands": RESISTOR_5,
    "SMD resistor (221)": SMD_RESISTOR,
    "Ceramic capacitor (104)": CERAMIC_CAPACITOR,
    "Film capacitor (104J)": FILM_CAPACITOR,
    "Electrolytic capacitor": ELECTROLYTIC_CAPACITOR,
    "Potentiometer (B10K)": POTENTIOMETER,
    "LED": LED,
    "Diode": DIODE,
    "Transistor (TO-92, TO-220)": TRANSISTOR,
    "IC (DIP)": IC_DIP,
    "Crystal": CRYSTAL,
}

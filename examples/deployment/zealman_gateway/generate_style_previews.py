"""Draw original SVG style illustrations. These are guides, not model outputs."""
from pathlib import Path

PALETTES = {
 'cinematic': ('#14272a','#c4b494','#dfb896','#172b36'),
 'xuanhuan': ('#142340','#516b83','#e1b791','#263750'),
 'period': ('#2d2927','#8f917a','#deb597','#434e44'),
 'anime': ('#405a82','#a6c9d2','#f6c6a5','#e6a36b'),
 'toon3d': ('#527376','#c6ceac','#f4bb91','#d78959'),
 'ink': ('#d5d2bf','#eeead6','#d5d1bd','#343d38'),
 'watercolor': ('#6d8894','#e4cac1','#edbca2','#82a89e'),
 'stopmotion': ('#b59065','#d9c5a1','#d79e7c','#50745f'),
 'noir': ('#0b1018','#889096','#c4c5bd','#202931'),
 'retro': ('#3d453d','#b8a37b','#d0a17c','#714d35'),
 'scifi': ('#0a1b31','#355579','#d6a99c','#124d60'),
 'documentary': ('#4d6459','#d2c7a7','#d6ac89','#78805e'),
 'commercial': ('#a8b7a3','#f3e5c3','#e2ba98','#577c60'),
 'custom': ('#393953','#c8b6cd','#e0af9d','#767fa8'),
}


def generate():
 out=Path(__file__).parent/'panel_branding/style-previews';out.mkdir(exist_ok=True)
 for key,(bg,light,skin,coat) in PALETTES.items():
  ink='#293531' if key not in ('noir','scifi','xuanhuan') else '#111b24'
  stroke='3' if key in ('anime','stopmotion','ink') else '1'
  texture='<filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".58" numOctaves="3" stitchTiles="stitch"/><feColorMatrix type="saturate" values="0"/><feComponentTransfer><feFuncA type="linear" slope=".09"/></feComponentTransfer><feBlend in="SourceGraphic" mode="soft-light"/></filter>'
  decor='<path d="M0 165Q65 109 126 147T260 116T360 166V240H0Z" fill="'+bg+'" opacity=".44"/>'
  if key in ('xuanhuan','period','ink'):
   decor+='<path d="M0 140 58 72 101 125 175 53 265 154 312 99 360 145V240H0Z" fill="'+bg+'" opacity=".45"/><circle cx="272" cy="52" r="25" fill="'+light+'" opacity=".65"/>'
  if key=='scifi':
   decor+='<path d="M0 195H360M0 207H360M0 219H360M20 0V240M340 0V240M10 235 160 140M350 235 200 140" stroke="#6be7d2" opacity=".4"/><rect x="247" y="26" width="64" height="104" rx="5" fill="none" stroke="#bd8de4" opacity=".8"/>'
  if key=='commercial':
   decor+='<ellipse cx="286" cy="204" rx="32" ry="7" fill="#294f3b" opacity=".25"/><rect x="266" y="133" width="38" height="67" rx="10" fill="#daead6" stroke="#8aa786"/><rect x="275" y="124" width="20" height="13" rx="4" fill="#577b63"/>'
  if key=='anime':
   decor+='<path d="m250 24 5 11 12 3-10 7 1 12-10-7-11 4 4-12-7-9 13 1Z" fill="#efd59b"/><path d="M41 34v82m-17-40h34" stroke="#edf5d0" stroke-width="3" opacity=".6"/>'
  if key=='ink':
   decor+='<path d="M292 232Q278 152 304 80m-14 79q-31-28-38-14m44-12q30-32 43-22m-36-17q-28-22-36-9" fill="none" stroke="#35473c" stroke-width="4" opacity=".65"/>'
  face=f'<path d="M155 158v-27h40v27" fill="{skin}"/><path d="M104 240v-25q0-58 52-69l21 15 22-15q51 11 51 69v25" fill="{coat}" stroke="{ink}" stroke-width="{stroke}"/><path d="m156 145 20 17-17 30-17-40m55-7-21 17 17 30 18-40" fill="{light}" opacity=".55"/><path d="M134 91q0-47 42-47t44 47v18q0 40-43 47-40-7-43-47Z" fill="{skin}" stroke="{ink}" stroke-width="{stroke}"/><path d="M131 98q-7-34 12-53 26-25 58-4 26 16 20 51-9-11-13-32-25 17-58 14-2 20-19 24Z" fill="{ink}"/><path d="m148 100 11-2m30 0 12 2" stroke="{ink}" stroke-width="3" stroke-linecap="round"/><ellipse cx="156" cy="107" rx="3" ry="4" fill="{ink}"/><ellipse cx="194" cy="107" rx="3" ry="4" fill="{ink}"/><path d="m175 107-4 15 8 1m-17 12q13 8 26-1" fill="none" stroke="{ink}" stroke-width="2" stroke-linecap="round"/><path d="M105 237q36-49 63-32l29 22m53 10q-27-35-54-17l-28 17" fill="none" stroke="{light}" stroke-width="13" stroke-linecap="round" opacity=".36"/>'
  if key=='watercolor':face='<g opacity=".83">'+face+'</g><ellipse cx="174" cy="210" rx="94" ry="55" fill="#d8a5b0" opacity=".14"/>'
  if key=='toon3d':face='<g filter="url(#shadow)">'+face+'</g>'
  if key=='stopmotion':face='<g transform="rotate(-2 177 140)">'+face+'</g>'
  svg=f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 240"><defs><linearGradient id="bg" x2="1" y2="1"><stop stop-color="{bg}"/><stop offset="1" stop-color="{light}"/></linearGradient><radialGradient id="glow"><stop stop-color="{light}" stop-opacity=".8"/><stop offset="1" stop-color="{bg}" stop-opacity="0"/></radialGradient><filter id="shadow"><feDropShadow dx="3" dy="5" stdDeviation="5" flood-opacity=".3"/></filter>{texture}</defs><rect width="360" height="240" fill="url(#bg)"/><ellipse cx="81" cy="59" rx="149" ry="139" fill="url(#glow)"/><g opacity=".4"><rect x="27" y="24" width="90" height="121" rx="3" fill="{light}"/><path d="M72 24v121M27 81h90" stroke="{bg}" stroke-width="5"/></g>{decor}<g filter="url(#grain)">{face}</g><rect x="8" y="8" width="344" height="224" rx="12" stroke="white" stroke-opacity=".15" fill="none"/><rect x="277" y="214" width="72" height="18" rx="8" fill="#101919" opacity=".55"/><text x="313" y="226" fill="#e3e7df" font-family="sans-serif" font-size="9" text-anchor="middle">风格示意</text></svg>'''
  (out/(key+'.svg')).write_text(svg)
 print('Created',len(PALETTES),'original style guides')


if __name__=='__main__':generate()

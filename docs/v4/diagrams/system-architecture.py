# Generates system-architecture.svg. Re-run: python3 docs/v4/diagrams/system-architecture.py && rsvg-convert -w 1640 docs/v4/diagrams/system-architecture.svg -o docs/v4/diagrams/system-architecture.png
from html import escape
W,H=1640,1120
BG="#0f1115"; INK="#e8e6e1"; MUTED="#8b8f98"; LINE="#3a3f4a"
C={"client":"#7aa2f7","edge":"#9ece6a","core":"#e0af68","engine":"#bb9af7","brain":"#f7768e","data":"#7dcfff"}
out=[]
def a(s): out.append(s)
def t(x,y,s,size=13,fill=INK,weight=400,anchor="start",mono=False,italic=False):
    fam="JetBrains Mono, monospace" if mono else "Inter, Noto Sans, sans-serif"
    a(f'<text x="{x}" y="{y}" font-family="{fam}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}"{" font-style=\"italic\"" if italic else ""}>{escape(s)}</text>')
def box(x,y,w,h,color,title=None,sub=None,fill_op=0.07,dash=None,rx=10,sw=1.4):
    d=f' stroke-dasharray="{dash}"' if dash else ""
    a(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{color}" fill-opacity="{fill_op}" stroke="{color}" stroke-width="{sw}"{d}/>')
    if title: t(x+12,y+22,title,14,color,700)
    if sub: t(x+12,y+39,sub,11,MUTED,mono=True)
def chip(x,y,w,h,label,color,sub=None,size=12):
    a(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{BG}" stroke="{color}" stroke-opacity="0.7" stroke-width="1"/>')
    cy=y+h/2+(-2 if sub else 4)
    t(x+w/2,cy,label,size,INK,600,"middle")
    if sub: t(x+w/2,cy+14,sub,10,MUTED,anchor="middle",mono=True)
def arrow(pts,color,label=None,lx=None,ly=None,dash=None,w=1.6,both=False,anchor="middle"):
    d=" ".join(("M" if i==0 else "L")+f"{x},{y}" for i,(x,y) in enumerate(pts))
    ds=f' stroke-dasharray="{dash}"' if dash else ""
    mid=color.strip("#")
    ms=f' marker-start="url(#s{mid})"' if both else ""
    a(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}"{ds} marker-end="url(#e{mid})"{ms}/>')
    if label:
        t(lx,ly,label,11,color,600,anchor,mono=True)

a(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">')
a("<defs>")
for c in set(list(C.values())+[MUTED,INK]):
    m=c.strip("#")
    a(f'<marker id="e{m}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>')
    a(f'<marker id="s{m}" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{c}"/></marker>')
a("</defs>")
a(f'<rect width="{W}" height="{H}" fill="{BG}"/>')
t(40,48,"Lyra v4 hybrid: system architecture",26,INK,700)
t(40,74,"API brain, everything else local · one user, laptop + phone on LAN · D-58…D-67 · docs/v4/system-design.md v1.1",13,MUTED)

# ---------- clients ----------
box(40,110,290,330,C["client"],"Laptop browser","localhost:2000 (paired once, confirm)")
chip(56,160,258,44,"Orb + transcript PWA",C["client"],"listening·thinking·speaking·looking")
chip(56,212,258,44,"RTC client",C["client"],"getUserMedia AEC/NS/AGC · Opus")
chip(56,264,258,44,"Perception worker",C["client"],"MediaPipe face+pose → features ≤2 Hz")
chip(56,316,258,44,"Keyframe on demand",C["client"],"1 JPEG ≤640px, only on look")
t(56,388,"No pixels leave the browser",11,MUTED,italic=True)
t(56,404,"except one keyframe per look call;",11,MUTED,italic=True)
t(56,420,"it is never stored or sent to the API.",11,MUTED,italic=True)

box(40,470,290,170,C["client"],"Phone (home LAN)","https://<laptop>.local")
chip(56,520,258,44,"Same PWA, full-screen orb",C["client"],"wake lock · install to home")
chip(56,572,258,44,"Pairing",C["client"],"QR one-time code → device cookie")

# ---------- edge ----------
box(380,110,230,250,C["edge"],"edge  (Caddy)","host net · :443 · lo:2000")
chip(396,162,198,40,"TLS (internal CA)",C["edge"])
chip(396,210,198,40,"Static PWA",C["edge"])
chip(396,258,198,40,"Proxy /api /rtc /ws",C["edge"])
chip(396,306,198,40,"CSP · header hygiene",C["edge"])

# ---------- core ----------
CX,CY,CW,CH=660,110,600,820
box(CX,CY,CW,CH,C["core"],"core  (FastAPI · no torch)","host network · 127.0.0.1:2324 + WebRTC UDP · auth · single DB writer")
# transport + session
def layer(y,h,label):
    a(f'<rect x="{CX+14}" y="{y}" width="{CW-28}" height="{h}" rx="8" fill="none" stroke="{LINE}" stroke-width="1"/>')
    t(CX+24,y+16,label,10,MUTED,700,mono=True)
layer(160,64,"transport/")
for i,(l,s) in enumerate([("WebRTC peer","aiortc · Opus"),("Data channels","control · keyframe"),("Signalling","/rtc/offer · pairing"),("/ws/text","text + tests")]):
    chip(CX+24+i*141,180,133,38,l,C["core"],s,11)
layer(232,58,"session/")
for i,(l,s) in enumerate([("Device auth","cookie · Origin allowlist"),("Session ↔ Connection","takeover → read-only"),("Reconnect ≤60 s","same device: instant")]):
    chip(CX+24+i*188,250,180,34,l,C["core"],s,11)
# pipeline
layer(298,250,"pipeline/  frames: System (never dropped) · Data/Control (dropped on interrupt, turn epoch)")
r1=[("AudioIn","48k→16k"),("VAD","Silero · 32 ms"),("TurnDetector","SmartTurn CPU·TA"),("Hear","/asr ∥ /ser")]
r2=[("AudioOut","20 ms paced"),("Speaker","→ engine /tts"),("Responder","ctx·brain·tools"),("TurnManager","user+agent states")]
bw,gap=124,14; x0=CX+28
for i,(l,s) in enumerate(r1): chip(x0+i*(bw+gap),320,bw,44,l,C["core"],s,12)
for i,(l,s) in enumerate(r2): chip(x0+i*(bw+gap),396,bw,44,l,C["core"],s,12)
for i in range(3):
    arrow([(x0+i*(bw+gap)+bw,342),(x0+(i+1)*(bw+gap)-2,342)],C["core"])
    arrow([(x0+(i+1)*(bw+gap),418),(x0+i*(bw+gap)+bw+2,418)],C["core"])
arrow([(x0+3*(bw+gap)+bw/2,364),(x0+3*(bw+gap)+bw/2,394)],C["core"])
chip(x0,456,170,40,"SpeechScheduler",C["core"],"crisis>reply>ack>initiative",11)
chip(x0+180,456,170,40,"ToolRunner",C["core"],"≤3 steps · ack >800 ms",11)
chip(x0+360,456,176,40,"Observers",C["core"],"turn trace · metrics",11)
t(x0,516,"barge-in: 400 ms speech → PauseSpeech · no words in 1.2 s → resume · words → epoch++",10,MUTED,mono=True)
t(x0,532,"eager end-of-turn → speculative reply held; no tool side effects until confirmed",10,MUTED,mono=True)
# bus
a(f'<line x1="{CX+24}" y1="566" x2="{CX+CW-24}" y2="566" stroke="{C["core"]}" stroke-width="3" stroke-opacity="0.6"/>')
t(CX+CW/2,560,"event bus, best-effort  (archive + tool writes go straight to the DB writer)",10,C["core"],600,"middle",mono=True)
layer(576,112,"domain/  pure logic, fake-clock tested")
for i,(l,s) in enumerate([("Companion","mood·style·relation"),("Perception","presence·affect"),("Initiative","minds·ledger"),("Persona+Safety","crisis·injection")]):
    chip(CX+24+i*141,596,133,40,l,C["core"],s,11)
chip(CX+24,642,CW-48,40,"Memory",C["core"],"archive (truth) · core blocks · bi-temporal facts · open loops · hybrid search",11)
layer(696,58,"jobs/  durable · idempotent · paused during live turns")
t(CX+24,738,"extract · reconcile · consolidate · profile · reflect · embed · backup",12,INK,mono=True)
layer(762,150,"ports/ → adapters/   (only app.py wires them)")
chip(CX+24,782,270,56,"BrainPort → egress gate",C["brain"],"kill switch · egress log · spend cap",11)
chip(CX+306,782,270,56,"EngineClient",C["engine"],"HearPort · VoicePort · SeePort · EmbedPort",11)
chip(CX+306,846,270,56,"brain adapters",C["brain"],"openai_compat (Gemini) · llama.cpp",11)
chip(CX+24,846,270,56,"Store repos + DB writer",C["data"],"live > jobs > maintenance",11)

# ---------- engine ----------
EX=1320
box(EX,110,290,450,C["engine"],"engine  (all local models)","bridge net · 127.0.0.1:2330")
chip(EX+16,160,258,46,"GPU scheduler + VRAM ledger",C["engine"],"live asr>tts>see>batch · peak ≤5.9 GB",11)
models=[("Whisper turbo + IndicConformer","GPU ~1.4 GB · resident"),("Indic-Mio TTS","GPU ~1.5 GB · fallback Kokoro/Piper CPU"),("SmolVLM2-500M","GPU ~1.1 GB · lazy, own child process"),("Profiles H / L","L: brain-local VRAM reserved, CPU TTS"),("emotion2vec+ (voice affect)","CPU"),("multilingual-e5-small","CPU · embeddings")]
for i,(l,s) in enumerate(models): chip(EX+16,216+i*54,258,46,l,C["engine"],s,11)
t(EX+16,548,"VRAM figures are [est]; measured at G0h",10,MUTED,italic=True)

# ---------- brain ----------
a(f'<line x1="1296" y1="590" x2="1630" y2="590" stroke="{C["brain"]}" stroke-dasharray="6 5" stroke-width="1.2"/>')
t(1300,610,"EGRESS BOUNDARY · text and labels only",11,C["brain"],700,mono=True)
box(EX,624,290,110,C["brain"],"Brain API  (internet)","Gemini · OpenAI-compatible",dash="5 4")
t(EX+14,690,"reply: gemini-3.5-flash",11,INK,mono=True)
t(EX+14,706,"think: gemini-3.1-pro-preview",11,INK,mono=True)
t(EX+14,722,"util:  gemini-3.5-flash-lite",11,INK,mono=True)
box(EX,756,290,96,C["brain"],"brain-local  (profile L)","llama.cpp · 127.0.0.1:2380")
t(EX+14,820,"swap-back target (G11); no GPU failover in H",11,INK)
t(EX+14,838,"Gemma 4 E4B → Qwen3.5-4B → Qwen3-4B",11,MUTED,mono=True)

# ---------- data ----------
box(660,960,600,120,C["data"],"data/  (host volume)",None)
for i,(l,s) in enumerate([("lyra.db","SQLite WAL · 22 tables"),("sqlite-vec + FTS5","in lyra.db"),("audio/","opt-in (D-48)"),("backups/ · traces/","nightly · per-turn")]):
    chip(676+i*144,1000,136,50,l,C["data"],s,11)

# ---------- arrows ----------
arrow([(330,200),(380,200)],C["edge"],"HTTPS",355,192)
arrow([(330,520),(365,520),(365,280),(380,280)],C["edge"])
arrow([(610,150),(660,150)],C["edge"])
t(635,168,"/api",11,C["edge"],600,"middle",mono=True)
# WebRTC media goes under edge, straight into core transport
arrow([(314,234),(342,234),(342,385),(640,385),(640,199),(682,199)],C["client"],dash="7 4",w=2.2,both=True)
arrow([(314,594),(342,594),(342,388)],C["client"],dash="7 4",w=1.6)
t(372,404,"WebRTC media + data channels",11,C["client"],600,mono=True)
t(372,419,"UDP, LAN host candidates,",11,C["client"],mono=True)
t(372,434,"straight to core (not via edge)",11,C["client"],mono=True)
# core -> engine
arrow([(1236,810),(1290,810),(1290,330),(1320,330)],C["engine"])
a(f'<text x="1284" y="470" transform="rotate(-90 1284 470)" font-family="JetBrains Mono, monospace" font-size="11" fill="{C["engine"]}" font-weight="600" text-anchor="middle">internal HTTP</text>')
# core -> brain api / local
arrow([(1236,874),(1302,874),(1302,680),(1320,680)],C["brain"])
arrow([(1302,804),(1320,804)],C["brain"],dash="4 4")
a(f'<text x="1314" y="745" transform="rotate(-90 1314 745)" font-family="JetBrains Mono, monospace" font-size="11" fill="{C["brain"]}" font-weight="600" text-anchor="middle">brain text</text>')
# core -> data
arrow([(820,902),(820,958)],C["data"])
# legend
lx,ly=40,700
t(lx,ly,"Legend",13,INK,700)
items=[(C["client"],"client (browser / phone)"),(C["edge"],"edge: TLS, static, proxy"),(C["core"],"core: sessions, pipeline, memory"),(C["engine"],"engine: local models, GPU"),(C["brain"],"brain: the only egress"),(C["data"],"data: one SQLite file")]
for i,(c,l) in enumerate(items):
    a(f'<rect x="{lx}" y="{ly+14+i*24}" width="14" height="14" rx="3" fill="{c}" fill-opacity="0.25" stroke="{c}"/>')
    t(lx+24,ly+26+i*24,l,12,INK)
a(f'<line x1="{lx}" y1="{ly+170}" x2="{lx+36}" y2="{ly+170}" stroke="{INK}" stroke-dasharray="7 4" stroke-width="2"/>')
t(lx+44,ly+174,"WebRTC (UDP) — bypasses edge",12,INK)
a(f'<line x1="{lx}" y1="{ly+194}" x2="{lx+36}" y2="{ly+194}" stroke="{INK}" stroke-width="2"/>')
t(lx+44,ly+198,"HTTP / in-process",12,INK)
t(lx,ly+232,"edge + core use host networking so ICE",11,MUTED,italic=True)
t(lx,ly+248,"advertises the LAN address (D-58).",11,MUTED,italic=True)
t(lx,ly+264,"Validated by spike S-1 first.",11,MUTED,italic=True)
a("</svg>")
open(__import__("pathlib").Path(__file__).with_name("system-architecture.svg"),"w").write("\n".join(out))

export const STYLE = `
:host{display:block;--bg:#fff;--card:#f3f6fb;--card2:#e6ecf5;--line:#d3dceb;--text:#12203a;--muted:#52627e;--accent:#0b7a43;--accent-ink:#fff;--on:#0b7a43;--warn:#8a5200;--warn-bg:#fff1d6;--bad:#b3261e;--bad-bg:#fde7e5;--pv:#eda100;--load:#2a78d6;--plan:#008300;--boost:#c2410c;--shadow:0 8px 30px rgba(18,32,58,.12);
 font-family:var(--ha-font-family-body,Roboto,system-ui,sans-serif);color:var(--text)}
:host([dark]){--bg:#0f1a30;--card:#15223c;--card2:#1f3050;--line:#2c3f63;--text:#eef3fc;--muted:#a3b3d0;--accent:#3ddc84;--accent-ink:#06250f;--on:#3ddc84;--warn:#ffc266;--warn-bg:#3a2c12;--bad:#ff9b92;--bad-bg:#43201f;--pv:#c98500;--load:#3987e5;--plan:#199e70;--boost:#f0883e;--shadow:0 8px 30px rgba(0,0,0,.45)}
*{box-sizing:border-box}
[hidden]{display:none!important}
.card{background:var(--bg);border-radius:20px;padding:20px;box-shadow:var(--shadow);display:grid;gap:16px;container-type:inline-size;min-width:0}
header,.row{display:flex;align-items:center;gap:10px;min-width:0}
header h2{font-size:1.25rem;font-weight:600;margin:0;flex:1;overflow-wrap:anywhere}
h3{font-size:1rem;font-weight:600;margin:0}
p{margin:0;line-height:1.45}
.muted{color:var(--muted);font-size:.86rem}
.grow{flex:1;min-width:0}
.wrap{flex-wrap:wrap}
.num{font-variant-numeric:tabular-nums}
button,select,input,textarea{font:inherit;color:inherit}
button{min-height:44px;border:1px solid var(--line);background:var(--card);border-radius:12px;padding:0 16px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:8px;font-weight:500}
button:hover{background:var(--card2)}
button:disabled{opacity:.5;cursor:not-allowed}
button.primary{background:var(--accent);color:var(--accent-ink);border-color:transparent}
.fold{flex-direction:column;align-items:flex-start;gap:2px;padding:4px 0 4px 22px;position:relative;text-align:left}
.fold::before{content:"▸";position:absolute;left:0;top:4px;color:var(--muted)}
.fold[aria-expanded=true]::before{content:"▾"}
button.icon{width:44px;padding:0;flex:none}
button.plain{background:none;border-color:transparent}
button.danger{color:var(--bad)}
:focus-visible{outline:3px solid var(--load);outline-offset:2px}
.badge{font-size:.78rem;font-weight:600;border-radius:99px;padding:5px 10px;background:var(--card2);color:var(--text);white-space:nowrap}
.badge.good{background:color-mix(in srgb,var(--on) 18%,transparent);color:var(--on)}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.bad{background:var(--bad-bg);color:var(--bad)}
.dot{width:10px;height:10px;border-radius:50%;background:var(--bad);flex:none}
.dot.good{background:var(--on)}
.seg{display:grid;grid-auto-flow:column;grid-auto-columns:1fr;background:var(--card);border-radius:14px;padding:4px;gap:4px}
.seg button{background:none;border:0;padding:0 6px}
.seg button[aria-pressed=true],.seg button[aria-selected=true]{background:var(--accent);color:var(--accent-ink);font-weight:600}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat b{display:block;font-size:1.55rem;font-weight:600;line-height:1.2}
.stat b small{font-size:.9rem;font-weight:500;color:var(--muted)}
.box{background:var(--card);border-radius:16px;padding:16px;display:grid;gap:12px;min-width:0}
.timers{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.timers li{display:flex;flex-wrap:wrap;gap:2px 12px;justify-content:space-between}
.timers .grow{flex:1 1 200px}
.timers .run{flex:0 0 100%;height:4px;border-radius:2px;background:var(--card2);overflow:hidden}
.timers .run i{display:block;height:100%;background:var(--muted)}
.bar{height:26px;border-radius:9px;background:var(--card2);position:relative;overflow:hidden}
.bar i{position:absolute;inset:0 auto 0 0;background:color-mix(in srgb,var(--on) 45%,var(--card2))}
.bar.live i{background:var(--on)}
.bar u{position:absolute;top:0;bottom:0;width:3px;background:var(--text)}
.bar u.min{background:var(--warn);width:2px}
.low{color:var(--warn);font-size:.86rem;font-weight:600}
.bar s{position:absolute;top:0;bottom:0;right:0;background:repeating-linear-gradient(135deg,transparent 0 5px,var(--line) 5px 7px)}
.limit{position:relative}
.limit input[type=range]{position:absolute;top:-9px;left:-8px;width:calc(100% + 16px);height:44px;min-height:44px;margin:0;appearance:none;background:none;cursor:pointer;border-radius:10px}
.limit input::-webkit-slider-runnable-track{height:44px;background:none}
.limit input::-moz-range-track{height:44px;background:none}
.limit input::-webkit-slider-thumb{appearance:none;width:16px;height:38px;margin-top:3px;border-radius:8px;background:var(--text);border:3px solid var(--card)}
.limit input::-moz-range-thumb{box-sizing:border-box;width:16px;height:38px;border-radius:8px;background:var(--text);border:3px solid var(--card)}
.trio{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.trio>*{display:grid;gap:2px;align-content:start;justify-items:start;min-width:0}
.trio>:nth-child(2){justify-items:center;text-align:center}
.trio>:nth-child(3){justify-items:end;text-align:right}
.trio button{background:none;border:0;padding:0;font-weight:400;min-height:44px}
.trio button b{text-decoration:underline;text-underline-offset:3px}
.split{display:grid;grid-template-columns:minmax(0,1fr) 44px;border-radius:11px}
@container (max-width:380px){.seg:has(.split){grid-template-columns:4fr 7fr 5fr;grid-auto-flow:row}}
.split.on{background:var(--accent)}
.split .caret{border-radius:11px}
.split.on .caret{color:var(--accent-ink)}
.flow{display:grid;gap:3px}
.flow>div{display:flex;gap:2px}
.flow span{min-width:0;flex-basis:0;display:flex;align-items:center;justify-content:center}
.flow .fb span{height:34px;font-size:.88rem;font-weight:600;white-space:nowrap;overflow:hidden}
.flow .fb span:first-child{border-radius:9px 0 0 9px}
.flow .fb span:last-child{border-radius:0 9px 9px 0}
.flow .fb span:only-child{border-radius:9px}
.flow .fb .p{background:var(--pv);color:#1b1400}
.flow .fb .g{background:var(--card2)}
.flow .br{height:22px;position:relative;color:var(--muted)}
.flow .br::before{content:"";position:absolute;left:1px;right:1px;height:8px;border:1px solid var(--line)}
.flow .top .br::before{bottom:0;border-bottom:0;border-radius:8px 8px 0 0}
.flow .low .br::before{top:0;border-top:0;border-radius:0 0 8px 8px}
.flow .top .br{align-items:flex-start}
.flow .low .br{align-items:flex-end}
.flow .br svg{background:var(--bg);padding:0 3px;box-sizing:content-box;position:relative}
.legend svg{vertical-align:-3px;margin-right:4px}
.legend b{color:var(--text);font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{background:var(--card2);border-radius:10px;padding:7px 11px;font-size:.88rem}
.chip span{color:var(--muted)}
.actions{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.more{padding:0;justify-self:start;color:var(--muted);font-size:.86rem}
.steps{list-style:none;margin:0;padding:0;display:grid;gap:6px}
@container (max-width:460px){.stat b{font-size:1.25rem}}
.note{border-radius:12px;padding:10px 14px;background:var(--warn-bg);color:var(--warn);font-size:.9rem}
.note.bad{background:var(--bad-bg);color:var(--bad)}
select,input:not([type=checkbox]):not([type=range]):not([type=file]),textarea{min-height:44px;width:100%;min-width:0;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:8px 12px}
.box select.vehicle{font-size:1.1rem;font-weight:600;background:var(--card2);border-color:transparent}
input:disabled,select:disabled{opacity:.6}
input[type=checkbox]{width:24px;height:24px;accent-color:var(--accent);flex:none;margin:0}
input[type=range]{width:100%;accent-color:var(--accent);min-height:44px;margin:0}
label.check{display:flex;gap:12px;align-items:center;min-height:44px;cursor:pointer}
.field{display:grid;gap:5px;min-width:0;align-content:start}
.field>label:not(.field),.field>.lab{font-size:.88rem;color:var(--muted)}
.unit{display:flex;align-items:center;gap:8px}
.unit>span{color:var(--muted);min-width:2.2em}
.err{color:var(--bad);font-size:.86rem}
.err:empty{display:none}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr));gap:14px}
dialog{border:0;border-radius:20px;padding:0;width:min(760px,calc(100vw - 16px));max-height:calc(100dvh - 24px);background:var(--bg);color:var(--text);box-shadow:var(--shadow)}
dialog::backdrop{background:rgba(5,10,22,.62)}
.dlg{display:grid;gap:16px;padding:20px;min-width:0;grid-template-columns:minmax(0,1fr)}
.dlg>header{position:sticky;top:0;background:var(--bg);margin:-20px -20px 0;padding:14px 20px;z-index:2;border-bottom:1px solid var(--line)}
.tabs{display:flex;flex-wrap:wrap;gap:4px}
.tabs button{border:0;background:none;padding:0 12px}
.tabs button[aria-selected=true]{background:var(--card2);font-weight:600}
.item{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 0;border-top:1px solid var(--line)}
.item:first-of-type{border-top:0}
.days{display:flex;flex-wrap:wrap;gap:6px}
.days label{min-width:44px;height:44px;border:1px solid var(--line);border-radius:10px;display:grid;place-items:center;cursor:pointer;position:relative}
.days input{position:absolute;opacity:0;inset:0;width:100%;height:100%;cursor:pointer}
.days label:has(:checked){background:var(--accent);color:var(--accent-ink);font-weight:600}
.days label:has(:focus-visible){outline:3px solid var(--load);outline-offset:2px}
table{width:100%;border-collapse:collapse;font-size:.88rem}
th,td{text-align:left;padding:7px 8px 7px 0;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word}
td .muted{overflow-wrap:anywhere}
th{color:var(--muted);font-weight:500}
.scroll{max-height:320px;overflow:auto}
.scroll th{overflow-wrap:anywhere}
.stack td{overflow-wrap:anywhere}
@media(max-width:420px){.stack th,.stack td{display:block;padding-right:0}.stack th{border:0;padding-bottom:0}.stack td{padding-top:2px}}
@media(max-width:420px){.scroll table{font-size:.76rem}.scroll td,.scroll th{padding-right:5px}}
.journal{display:grid;gap:0}
.journal>div{border-top:1px solid var(--line);padding:10px 0;display:grid;gap:3px}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:.84rem;color:var(--muted)}
.legend i{display:inline-block;width:16px;height:4px;border-radius:2px;margin-right:6px;vertical-align:middle}
.legend i.fill{height:12px;border-radius:3px}
.chart{position:relative;min-width:0}
.chart svg{display:block;width:100%;height:auto;touch-action:pan-y}
.chart text{fill:var(--muted);font-size:11px}
.chart text.mark{fill:var(--text);font-weight:600;font-size:12px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.rule{display:flex;align-items:center;gap:14px}
.rule::before,.rule::after{content:"";flex:1;border-top:1px solid var(--line)}
.rule h3{color:var(--muted);font-size:.9rem;letter-spacing:.03em;text-transform:uppercase;text-align:center}
.plans{display:grid;gap:10px}
.pl{display:grid;grid-template-columns:44px minmax(0,5fr) minmax(0,3fr) minmax(0,5fr) 56px 44px;gap:8px 12px;align-items:end;position:relative}
.pl>label,.pl-day{display:grid;gap:5px;min-width:0}
.pl .lab{font-size:.88rem;color:var(--muted)}
.pl-no{padding:0;color:var(--muted)}
.pl.on .pl-no{color:var(--accent);font-weight:700}
.pl-more{grid-column:2/-1}
.pick{justify-content:space-between;width:100%;background:var(--bg);border-radius:10px;padding:0 12px;font-weight:400}
.pick span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.add{justify-self:start;padding:0 12px}
input[type=checkbox].sw{appearance:none;width:50px;height:44px;background:none;position:relative;cursor:pointer;border-radius:12px}
.sw::before{content:"";position:absolute;inset:9px 0;border-radius:13px;background:var(--card2);border:1px solid var(--muted)}
.sw::after{content:"";position:absolute;top:13px;left:4px;width:18px;height:18px;border-radius:50%;background:var(--muted)}
.sw:checked::before{background:var(--accent);border-color:var(--accent)}
.sw:checked::after{left:28px;background:var(--accent-ink)}
@media(max-width:620px){#plan-preview .stat b{font-size:1.15rem}.pl{grid-template-columns:32px minmax(0,1fr) minmax(0,1fr) 50px;grid-template-areas:"n d d o" "x t g g";gap:8px}.pl-no{grid-area:n}.pl-day{grid-area:d}.pl-time{grid-area:t}.pl-goal{grid-area:g}.pl-on{grid-area:o}.pl-del{grid-area:x}.pl-del button{width:32px}.pl-time input{padding:8px 6px!important}.pl+.pl{border-top:1px solid var(--line);padding-top:10px}}
.tip{position:absolute;top:0;pointer-events:none;background:var(--card2);border-radius:10px;padding:8px 10px;font-size:.82rem;box-shadow:var(--shadow);min-width:150px;z-index:1}
details>summary{cursor:pointer;min-height:44px;display:flex;align-items:center;gap:8px;font-weight:500}
details>summary::before{content:"▸";color:var(--muted)}
details[open]>summary::before{content:"▾"}
.toast{position:sticky;bottom:8px;justify-self:center;background:var(--card2);border-radius:12px;padding:10px 16px;box-shadow:var(--shadow)}
.hours{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.hours>div{display:grid;grid-template-columns:2.4em 1fr 1fr;gap:4px;align-items:center}
.hours input{padding:4px 6px!important}
@media(prefers-reduced-motion:no-preference){.bar i{transition:width .6s}.live-dot{animation:p 1.6s infinite}}
@keyframes p{50%{opacity:.35}}
`;

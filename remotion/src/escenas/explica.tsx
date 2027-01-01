// Escenas de los videos explicativos. Cada una recibe solo textos, números e imágenes (ver tools/flujo_explicativo.py).
import React from 'react';
import {Img, random, staticFile} from 'remotion';
import {AbsoluteFill, Easing, Fuente, PropsEscena, Tema, cabe, clamp, enLineas, interpolate, rebote, suave, useMedidas} from './base';

const MARGEN = 0.86;
const claroDe = (e: any) => e.fondo === 'claro' || (e.fondo === 'color' && e.acentoClaro);
const tinta = (e: any, tema: Tema) => (claroDe(e) ? '#101016' : tema.texto);

/** Fondo vivo: oscuro (con luz del color del video), del color del video, o claro. */
export const Fondo: React.FC<{e: any; f: number; tema: Tema}> = ({e, f, tema}) => {
  const {W, H, u} = useMedidas();
  const c = tema.acento;
  const x = 74 + Math.sin(f / 38) * 9, y = 84 + Math.cos(f / 45) * 6;
  const base = e.fondo === 'color' ? `radial-gradient(circle at ${100 - x}% ${100 - y}%, color-mix(in srgb, ${c} 82%, white) 0%, ${c} 45%, color-mix(in srgb, ${c} 72%, black) 100%)`
    : e.fondo === 'claro' ? `radial-gradient(circle at ${x}% ${y}%, color-mix(in srgb, ${c} 20%, #f3f2ee) 0%, #f3f2ee 45%, #e9e7e1 100%)`
    : `radial-gradient(circle at ${x}% ${y}%, color-mix(in srgb, ${c} 48%, #08080e) 0%, #0b0b14 42%, #07070c 100%)`;
  return (
    <AbsoluteFill style={{background: base}}>
      <svg width={W} height={H} style={{position: 'absolute', opacity: e.fondo === 'claro' ? 0.13 : 0.1}}>
        <defs><pattern id="p" width={u * 5} height={u * 5} patternUnits="userSpaceOnUse" patternTransform={`translate(${f * 0.35} ${f * 0.2})`}>
          <circle cx={u} cy={u} r={u * 0.22} fill={claroDe(e) ? '#000' : '#fff'} /></pattern></defs>
        <rect width={W} height={H} fill="url(#p)" />
      </svg>
    </AbsoluteFill>
  );
};

/** Entra con un golpe de zoom y se va hacia la cámara: así las escenas se encadenan sin cortes secos. */
const Marco: React.FC<PropsEscena & {children: React.ReactNode}> = ({e, f, tema, children}) => {
  const {W} = useMedidas();
  const n = e.frames;
  const entra = suave(f, 0, 7, 0, 1);
  const sale = e.ultima ? 0 : interpolate(f, [n - 6, n - 1], [0, 1], {...clamp, easing: Easing.in(Easing.cubic)});
  const borra = (1 - entra) * W * 0.012 + sale * W * 0.014;
  return (
    <AbsoluteFill style={{background: '#000'}}>
      <Fondo e={e} f={f} tema={tema} />
      <AbsoluteFill style={{transform: `scale(${0.93 + 0.07 * entra + 0.16 * sale + 0.02 * (f / n)})`, opacity: Math.min(entra, 1 - sale * 0.8),
        filter: borra > 0.4 ? `blur(${borra}px)` : undefined}}>{children}</AbsoluteFill>
    </AbsoluteFill>
  );
};

const Centro: React.FC<{children: React.ReactNode; hueco?: number; sube?: number; solo?: boolean}> = ({children, hueco = 3, sube = 0.06, solo}) => {
  const {W, H, u} = useMedidas();
  return <AbsoluteFill style={{flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: u * hueco, paddingBottom: W > H ? (solo ? 0 : H * 0.25) : H * sube * 2}}>{children}</AbsoluteFill>;
};

const Linea: React.FC<{texto: string; f: number; desde: number; tam: number; color: string; fuente: string; peso?: number; max?: number}> = (p) => (
  <div style={{display: 'flex', flexDirection: 'column', alignItems: 'center'}}>
    {enLineas(p.texto, p.max || 26).map((l, i) => {
      const g = p.f - p.desde - i * 3;
      return <div key={i} style={{fontFamily: Fuente(p.fuente), fontWeight: p.peso || 700, fontSize: p.tam, lineHeight: 1.16, color: p.color, whiteSpace: 'nowrap',
        opacity: suave(g, 0, 7, 0, 1), transform: `translateY(${suave(g, 0, 9, p.tam * 0.6, 0)}px)`}}>{l}</div>;
    })}
  </div>
);

/** titulo: {texto, antes?}  Letras gigantes que suben una a una. */
export const Titulo: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, H, u, vertical} = useMedidas();
  const ls = enLineas(String(e.texto).toUpperCase(), vertical ? Math.max(9, ...String(e.texto).split(' ').map((w: string) => w.length)) : 16);
  const largo = Math.max(...ls.map((l) => l.length));
  const tam = Math.min(cabe('x'.repeat(largo), W * MARGEN, u * 42, 0.74), (H * 0.5) / ls.length);
  let k = 0;
  return (
    <Marco {...p}><Centro hueco={2} solo>
      {e.antes ? <Linea texto={e.antes} f={f} desde={2} tam={u * 6} color={tinta(e, tema)} fuente={tema.fuente} /> : null}
      <div>{ls.map((l, i) => (
        <div key={i} style={{display: 'flex', justifyContent: 'center', overflow: 'hidden', lineHeight: 1.02}}>
          {[...l].map((c, j) => {
            const s = rebote(f - 2 - (k++) * 1.1, fps, 14, 190);
            return <span key={j} style={{display: 'inline-block', whiteSpace: 'pre', fontFamily: Fuente(tema.fuenteTitulo), fontSize: tam, color: tinta(e, tema),
              transform: `translateY(${interpolate(s, [0, 1], [105, 0])}%) rotate(${interpolate(s, [0, 1], [9, 0])}deg)`}}>{c}</span>;
          })}
        </div>))}
      </div>
      <div style={{height: u * 1.5, width: W * 0.34 * suave(f, 12, 26, 0, 1), background: e.fondo === 'color' ? tinta(e, tema) : tema.acento, borderRadius: u}} />
    </Centro></Marco>
  );
};

const conComas = (v: number, dec: number) => v.toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

/** numero: {valor, decimales?, prefijo?, sufijo?, antes?, texto?, baja?}  El número sube con unas barras detrás. */
export const Numero: React.FC<PropsEscena> = (p) => {
  const {e, f, tema} = p;
  const {W, H, u} = useMedidas();
  const fin = Math.min(38, e.frames * 0.55), k = interpolate(f, [4, fin], [0, 1], {...clamp, easing: Easing.out(Easing.exp)});
  const dec = e.decimales || 0;
  const pon = (v: number) => `${e.prefijo || ''}${conComas(v, dec)}`;
  const largo = pon(e.valor).length + String(e.sufijo || '').length * (String(e.sufijo || '').length > 2 ? 0 : 1);
  const tam = Math.min(cabe('x'.repeat(Math.max(3, largo)), W * MARGEN, u * 40, 0.68), W > H ? H * 0.28 : H * 0.4);
  const sufLargo = String(e.sufijo || '').trim().length > 2;
  const n = 12, golpe = f > fin ? Math.exp(-(f - fin) / 5) : 0;
  return (
    <Marco {...p}>
      <AbsoluteFill style={{flexDirection: 'row', alignItems: 'flex-end', gap: u * 1.2, padding: `0 ${u * 4}px`, opacity: 0.42}}>
        {Array.from({length: n}, (_, i) => {
          const r = (i + 1) / n, alto = (e.baja ? 1.06 - r * 0.9 : 0.1 + r * r * 0.9) * (0.9 + 0.1 * random(`b${i}`));
          return <div key={i} style={{flex: 1, height: H * 0.62 * alto * suave(f, 2 + i * 1.6, 20 + i * 1.6, 0, 1), borderRadius: `${u}px ${u}px 0 0`,
            background: `linear-gradient(to top, transparent, ${e.fondo === 'color' ? 'rgba(255,255,255,.75)' : tema.acento})`}} />;
        })}
      </AbsoluteFill>
      <Centro hueco={1.5}>
        {e.antes ? <Linea texto={e.antes} f={f} desde={0} tam={u * 6.4} color={tinta(e, tema)} fuente={tema.fuente} /> : null}
        <div style={{fontFamily: Fuente(tema.fuenteTitulo), fontSize: tam, lineHeight: 1, color: tinta(e, tema), whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums',
          transform: `scale(${1 + 0.08 * golpe})`, textShadow: claroDe(e) ? undefined : `0 ${u}px ${u * 5}px rgba(0,0,0,.5)`}}>{pon(e.valor * k)}{sufLargo ? '' : e.sufijo}</div>
        {sufLargo ? <Linea texto={String(e.sufijo).trim()} f={f} desde={6} tam={W > H ? u * 9 : u * 13} color={e.fondo === 'color' ? tinta(e, tema) : tema.acento} fuente={tema.fuenteTitulo} /> : null}
        {e.texto ? <Linea texto={e.texto} f={f} desde={12} tam={u * 6.4} color={tinta(e, tema)} fuente={tema.fuente} /> : null}
      </Centro>
    </Marco>
  );
};

/** buscador: {consulta, texto?}  Una barra de búsqueda que se escribe sola. */
export const Buscador: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, u} = useMedidas();
  const q = String(e.consulta), fin = Math.min(e.frames * 0.55, 8 + q.length * 1.7);
  const n = Math.floor(interpolate(f, [8, fin], [0, q.length], clamp));
  const ancho = W * MARGEN, tam = cabe(q + 'xx', ancho - u * 24, u * 6.6, 0.58);
  const s = rebote(f, fps, 14, 150);
  const clic = f > fin ? Math.exp(-((f - fin - 2) ** 2) / 10) : 0;
  return (
    <Marco {...p}><Centro hueco={7}>
      <div style={{width: ancho * interpolate(s, [0, 1], [0.35, 1]), position: 'relative', transform: `scale(${1 - 0.03 * clic})`}}>
        <div style={{position: 'absolute', inset: -u * 0.8, borderRadius: u * 9, filter: `blur(${u * 1.7}px)`, opacity: 0.9,
          background: `conic-gradient(from ${f * 6}deg, #ff3d57, #ffb300, #24d67a, #1fa2ff, #a34bff, #ff3d57)`}} />
        <div style={{position: 'relative', height: u * 15, borderRadius: u * 8, background: '#fff', display: 'flex', alignItems: 'center', padding: `0 ${u * 5}px`, gap: u * 3.4, overflow: 'hidden'}}>
          <svg width={u * 7} height={u * 7} viewBox="0 0 24 24" fill="none" stroke="#5b5f6b" strokeWidth={2.4} strokeLinecap="round" style={{flexShrink: 0}}><circle cx="11" cy="11" r="7" /><path d="m20.5 20.5-4.4-4.4" /></svg>
          <span style={{fontFamily: Fuente(tema.fuente), fontWeight: 600, fontSize: tam, color: '#15161b', whiteSpace: 'pre'}}>{q.slice(0, n)}
            <span style={{display: 'inline-block', width: tam * 0.07, height: tam * 1.05, background: '#15161b', verticalAlign: 'text-bottom', opacity: f < fin || Math.floor(f / 9) % 2 ? 1 : 0}} /></span>
        </div>
      </div>
      {e.texto ? <Linea texto={e.texto} f={f} desde={fin + 3} tam={u * 8.6} color={tinta(e, tema)} fuente={tema.fuenteTitulo} max={20} /> : null}
    </Centro></Marco>
  );
};

/** mapa: {pais, puntos: {cols, filas, celdas: [[x, y]]}, texto?}  El país hecho de puntos que aparecen desde el centro. */
export const Mapa: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, H, u} = useMedidas();
  const {cols, filas, celdas} = e.puntos;
  const lado = Math.min((W * MARGEN) / cols, (W > H ? H * 0.38 : H * 0.5) / filas), cx = cols / 2, cy = filas / 2;
  const color = e.fondo === 'color' ? tinta(e, tema) : tema.acento;
  return (
    <Marco {...p}><Centro hueco={4}>
      <svg width={cols * lado} height={filas * lado} style={{overflow: 'visible'}}>
        {celdas.map(([x, y]: number[], i: number) => {
          const d = Math.hypot(x + 0.5 - cx, y + 0.5 - cy) / Math.hypot(cx, cy);
          const s = Math.max(0, rebote(f - 2 - d * 20 - random(`m${i}`) * 3, fps, 10, 190));
          const onda = Math.exp(-(((f - 26) / 22 - d) ** 2) / 0.012);
          return <circle key={i} cx={(x + 0.5) * lado} cy={(y + 0.5) * lado} r={lado * 0.41 * s * (1 + 0.35 * onda)} fill={color} opacity={0.82 + 0.18 * onda} />;
        })}
      </svg>
      <Linea texto={String(e.pais).toUpperCase()} f={f} desde={8} tam={cabe(String(e.pais), W * MARGEN, u * 13, 0.76)} color={tinta(e, tema)} fuente={tema.fuenteTitulo} max={40} />
      {e.texto ? <Linea texto={e.texto} f={f} desde={14} tam={u * 6.2} color={tinta(e, tema)} fuente={tema.fuente} /> : null}
    </Centro></Marco>
  );
};

/** cuadricula: {srcs: [imagen] | svgs: [icono], texto}  Muchas fotos (o iconos) que caen en su sitio y el texto encima. */
export const Cuadricula: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, H, u, vertical} = useMedidas();
  const cols = vertical ? 3 : 5, filas = vertical ? 5 : 3, piezas = (e.srcs || e.svgs || []) as string[];
  const ancho = (W * 1.16) / cols, alto = (H * 1.14) / filas;
  return (
    <Marco {...p}>
      <AbsoluteFill style={{transform: `rotate(-5deg) translate(${-W * 0.08}px, ${-H * 0.07 - f * 0.5}px)`}}>
        {piezas.length ? Array.from({length: cols * filas}, (_, i) => {
          const x = i % cols, y = Math.floor(i / cols), s = Math.max(0, rebote(f - random(`c${i}`) * 14, fps, 13, 160));
          const pieza = piezas[(x + y * 2) % piezas.length];
          return (
            <div key={i} style={{position: 'absolute', left: x * ancho + u, top: y * alto + u, width: ancho - u * 2, height: alto - u * 2, borderRadius: u * 3, overflow: 'hidden',
              transform: `scale(${s})`, background: e.srcs ? '#222' : (x + y) % 2 ? tema.acento : 'rgba(255,255,255,.13)', display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
              {e.srcs ? <Img src={staticFile(pieza)} style={{width: '100%', height: '100%', objectFit: 'cover'}} />
                : <div style={{width: '46%', aspectRatio: '1'}} dangerouslySetInnerHTML={{__html: pieza}} />}
            </div>
          );
        }) : null}
      </AbsoluteFill>
      <AbsoluteFill style={{background: 'radial-gradient(ellipse at center, rgba(0,0,0,.82) 0%, rgba(0,0,0,.5) 60%, rgba(0,0,0,.3) 100%)', opacity: suave(f, 6, 16, 0, 1)}} />
      <Centro><Linea texto={e.texto} f={f} desde={8} tam={cabe('x'.repeat(Math.max(...enLineas(e.texto, 16).map((l) => l.length))), W * MARGEN, u * 12, 0.7)} color="#fff" fuente={tema.fuenteTitulo} max={16} /></Centro>
    </Marco>
  );
};

/** clip: {clip | src, texto, clave?}  Texto grande sobre un video o una foto. */
export const SobreClip: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, u} = useMedidas();
  const src = e.clip ? staticFile(`${e.clip.base}/${String(1 + (f % e.clip.n)).padStart(5, '0')}.jpg`) : e.src ? staticFile(e.src) : null;
  const ls = enLineas(String(e.texto), 15), tam = cabe('x'.repeat(Math.max(...ls.map((l) => l.length))), W * MARGEN, u * 14, 0.7);
  const [fx, fy] = e.foco || [0.5, 0.5], clave = String(e.clave || '').toLowerCase();
  let k = 0;
  return (
    <Marco {...p}>
      {src ? <Img src={src} style={{position: 'absolute', width: '100%', height: '100%', objectFit: 'cover', objectPosition: `${fx * 100}% ${fy * 100}%`, transform: `scale(${1.04 + 0.12 * (f / e.frames)})`}} /> : null}
      {src ? <AbsoluteFill style={{background: 'linear-gradient(to bottom, rgba(0,0,0,.35), rgba(0,0,0,.62) 50%, rgba(0,0,0,.45))'}} /> : null}
      <Centro hueco={0.5}>{ls.map((l, i) => (
        <div key={i} style={{display: 'flex', gap: tam * 0.26}}>{l.split(' ').map((w, j) => {
          const s = rebote(f - 3 - (k++) * 3.2, fps, 13, 190), es = clave && clave.split(' ').includes(w.toLowerCase().replace(/[.,¿?¡!]/g, ''));
          return <span key={j} style={{fontFamily: Fuente(tema.fuenteTitulo), fontSize: tam, lineHeight: 1.1, color: es ? tema.acento : '#fff', whiteSpace: 'nowrap', opacity: Math.min(1, Math.max(0, s * 1.6)),
            transform: `translateY(${interpolate(s, [0, 1], [tam * 0.7, 0])}px)`, textShadow: `0 ${u * 0.6}px ${u * 3}px rgba(0,0,0,.75)`}}>{w}</span>;
        })}</div>))}
      </Centro>
    </Marco>
  );
};

/** frase: {palabras: [{w, c (cuadro)}], clave?}  La frase, palabra a palabra con la voz. */
export const Frase: React.FC<PropsEscena> = (p) => {
  const {e, f, tema} = p;
  const {W, u} = useMedidas();
  const ps = e.palabras as {w: string; c: number}[];
  const letras = ps.reduce((s, x) => s + x.w.length + 1, 0), tam = u * (letras < 35 ? 12.5 : letras < 70 ? 10 : 8);
  const clave = String(e.clave || '').toLowerCase().split(' ');
  return (
    <Marco {...p}><Centro solo>
      <div style={{width: W * MARGEN, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: `${tam * 0.1}px ${tam * 0.27}px`}}>
        {ps.map((x, i) => {
          const g = f - x.c + 2, es = clave.includes(x.w.toLowerCase().replace(/[.,¿?¡!]/g, ''));
          return <span key={i} style={{fontFamily: Fuente(tema.fuenteTitulo), fontSize: tam, lineHeight: 1.14, opacity: suave(g, 0, 4, 0.13, 1),
            color: es && e.fondo !== 'color' ? tema.acento : tinta(e, tema), transform: `translateY(${suave(g, 0, 6, tam * 0.14, 0)}px)`}}>{x.w}</span>;
        })}
      </div>
    </Centro></Marco>
  );
};

/** cta: {texto, boton, despues?}  La frase final: qué hacer. */
export const Cta: React.FC<PropsEscena> = (p) => {
  const {e, f, fps, tema} = p;
  const {W, u} = useMedidas();
  const b = String(e.boton), s = rebote(f - 8, fps, 9, 150), late = 1 + 0.035 * Math.max(0, Math.sin((f - 30) / 5)) * (f > 30 ? 1 : 0);
  const tam = cabe(b, W * 0.66, u * 13, 0.72), fondoClaro = claroDe(e);
  return (
    <Marco {...p}><Centro hueco={5} solo>
      <Linea texto={e.texto} f={f} desde={1} tam={u * 8.4} color={tinta(e, tema)} fuente={tema.fuente} max={20} />
      <div style={{transform: `scale(${Math.max(0, s) * late}) rotate(${interpolate(s, [0, 1], [-8, 0])}deg)`, background: fondoClaro ? '#101016' : '#fff', color: fondoClaro ? '#fff' : '#101016',
        fontFamily: Fuente(tema.fuenteTitulo), fontSize: tam, lineHeight: 1, padding: `${tam * 0.42}px ${tam * 0.7}px`, borderRadius: tam, whiteSpace: 'nowrap', boxShadow: `0 ${u * 2}px ${u * 7}px rgba(0,0,0,.4)`}}>{b.toUpperCase()}</div>
      {e.despues ? <Linea texto={e.despues} f={f} desde={18} tam={u * 6.2} color={tinta(e, tema)} fuente={tema.fuente} /> : null}
    </Centro></Marco>
  );
};

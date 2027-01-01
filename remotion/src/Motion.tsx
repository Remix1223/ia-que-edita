// Motion graphics del estilo C (Motion YouTuber) de Luna. Las escenas van una detrás de otra: Luna pone
// cada una en su segundo del video. «tarjeta», «numero» y «lista» tapan la pantalla con un fondo animado de
// color; «junto» va con fondo transparente al lado de la persona.
import React, {createContext, useContext, useEffect, useState} from 'react';
import {AbsoluteFill, Img, continueRender, delayRender, interpolate, spring, staticFile, useCurrentFrame,
  useVideoConfig, Easing} from 'remotion';

type PalabraT = {w: string; t: number};
type Item = {texto: string; t: number; icono?: string; svg?: string};
export type Escena = {
  tipo: 'tarjeta' | 'numero' | 'lista' | 'junto' | 'contador' | 'logo' | 'titulo' | 'inserto';
  t0: number; t1: number; inicio: number; frames: number;
  palabras?: PalabraT[]; clave?: string; icono?: string; svg?: string; lado?: 'izq' | 'der';
  numero?: string; titulo?: string; items?: Item[];
  valor?: number; decimales?: number; prefijo?: string; sufijo?: string; color?: string; antes?: string;
  src?: string; clip?: {base: string; n: number}; foco?: number[]; encaja?: boolean;
};
export type MotionProps = {
  width: number; height: number; fps: number; frames: number;
  fuentes: {nombre: string; archivo: string}[]; fuente: string; colores: string[];
  escenas: Escena[];
  paso?: number;   // preview: se dibuja 1 de cada «paso» cuadros (mismo ritmo de animación, menos cuadros)
};

// fps «lógico» de las animaciones: el de la línea de tiempo aunque la composición se dibuje a menos cuadros
const Cfg = createContext({fps: 30});
const useCfg = () => {
  const v = useVideoConfig();
  return {width: v.width, height: v.height, fps: useContext(Cfg).fps};
};

const clamp = {extrapolateLeft: 'clamp' as const, extrapolateRight: 'clamp' as const};

const useFuentes = (fuentes: MotionProps['fuentes']) => {
  const [handle] = useState(() => delayRender('fuentes'));
  useEffect(() => {
    Promise.all(fuentes.map((f) => new FontFace(f.nombre, `url(${staticFile('fuentes/' + f.archivo)})`, {weight: '100 900'}).load()
      .then((ff) => document.fonts.add(ff)).catch(() => null)))
      .then(() => continueRender(handle));
  }, [fuentes, handle]);
};

// pseudo-azar estable (el mismo cuadro siempre igual)
const azar = (i: number) => {
  const x = Math.sin(i * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
};

const Icono: React.FC<{svg?: string; tam: number; f: number; brillo?: boolean}> = ({svg, tam, f, brillo = true}) => {
  const {fps} = useCfg();
  if (!svg) return null;
  const s = spring({frame: f, fps, config: {damping: 11, stiffness: 160, mass: 0.7}});
  const flota = Math.sin(f / 14) * tam * 0.03;
  return (
    <div style={{width: tam, height: tam, transform: `translateY(${flota}px) scale(${interpolate(s, [0, 1], [0.3, 1])}) rotate(${interpolate(s, [0, 1], [-25, 0])}deg)`,
      opacity: interpolate(f, [0, 4], [0, 1], clamp),
      filter: brillo ? `drop-shadow(0 0 ${tam * 0.08}px rgba(140,190,255,0.9)) drop-shadow(0 ${tam * 0.06}px ${tam * 0.1}px rgba(0,0,0,0.45))` : undefined}}
      dangerouslySetInnerHTML={{__html: svg}} />
  );
};

// fondo de color animado: degradado que gira despacio y manchas de luz que flotan
const Fondo: React.FC<{f: number; colores: string[]}> = ({f, colores}) => {
  const {width: W, height: H} = useCfg();
  const ang = 135 + f * 0.6;
  const manchas = [0, 1, 2, 3].map((i) => {
    const x = (0.2 + 0.6 * azar(i + 1)) * W + Math.sin(f / (30 + i * 7) + i) * W * 0.12;
    const y = (0.15 + 0.7 * azar(i + 7)) * H + Math.cos(f / (36 + i * 5) + i) * H * 0.08;
    const r = (0.35 + 0.25 * azar(i + 3)) * W;
    return <div key={i} style={{position: 'absolute', left: x - r / 2, top: y - r / 2, width: r, height: r, borderRadius: '50%',
      background: `radial-gradient(circle, rgba(120,170,255,${0.32 - i * 0.05}) 0%, rgba(120,170,255,0) 70%)`}} />;
  });
  return (
    <AbsoluteFill style={{background: `linear-gradient(${ang}deg, ${colores[0]} 0%, ${colores[1]} 55%, ${colores[0]} 100%)`}}>
      {manchas}
      <AbsoluteFill style={{background: 'radial-gradient(ellipse at center, rgba(0,0,0,0) 55%, rgba(0,0,10,0.45) 100%)'}} />
    </AbsoluteFill>
  );
};

// entra con desenfoque de movimiento (zoom + blur) y sale barriendo hacia un lado
const Transicion: React.FC<{f: number; n: number; children: React.ReactNode}> = ({f, n, children}) => {
  const {width: W} = useCfg();
  const entra = interpolate(f, [0, 6], [0, 1], {...clamp, easing: Easing.out(Easing.cubic)});
  const sale = interpolate(f, [n - 6, n], [0, 1], {...clamp, easing: Easing.in(Easing.cubic)});
  return (
    <AbsoluteFill style={{opacity: Math.min(entra, 1 - sale * 0.9),
      filter: `blur(${(1 - entra) * 18 + sale * 22}px)`,
      transform: `scale(${1.08 - 0.08 * entra}) translateX(${-sale * W * 0.35}px)`}}>
      {children}
    </AbsoluteFill>
  );
};

// palabras que salen a la par de la voz; la clave más grande; al final se dispersan
const Frase: React.FC<{e: Escena; f: number; fuente: string; tam: number; ancho: number}> = ({e, f, fuente, tam, ancho}) => {
  const {fps} = useCfg();
  const n = e.frames;
  const ps = e.palabras || [];
  const clave = (e.clave || '').toLowerCase();
  return (
    <div style={{display: 'flex', flexWrap: 'wrap', justifyContent: 'center', alignItems: 'baseline', width: ancho,
      gap: `${tam * 0.12}px ${tam * 0.28}px`}}>
      {ps.map((p, i) => {
        const fi = Math.round((p.t - e.t0) * fps);
        const g = f - fi;
        const esClave = p.w.toLowerCase().replace(/[.,¿?¡!]/g, '') === clave;
        const disp = interpolate(f, [n - 9, n], [0, 1], clamp);
        const dx = (azar(i + 11) - 0.5) * tam * 3 * disp;
        const dy = (azar(i + 23) - 0.5) * tam * 2 * disp;
        return (
          <span key={i} style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: esClave ? 900 : 700,
            fontSize: esClave ? tam * 1.45 : tam, color: '#fff', lineHeight: 1.05,
            opacity: g < 0 ? 0 : interpolate(g, [0, 4], [0, 1], clamp) * (1 - disp),
            filter: `blur(${interpolate(g, [0, 5], [10, 0], clamp) + disp * 8}px)`,
            transform: `translate(${dx}px, ${interpolate(g, [0, 6], [tam * 0.5, 0], {...clamp, easing: Easing.out(Easing.back(2))}) + dy}px)`,
            textShadow: esClave ? `0 0 ${tam * 0.35}px rgba(120,180,255,0.75), 0 ${tam * 0.06}px ${tam * 0.12}px rgba(0,0,0,0.5)`
              : `0 ${tam * 0.05}px ${tam * 0.1}px rgba(0,0,0,0.45)`}}>
            {p.w.replace(/[,]/g, '')}
          </span>
        );
      })}
    </div>
  );
};

const Tarjeta: React.FC<{e: Escena; f: number; fuente: string; colores: string[]}> = ({e, f, fuente, colores}) => {
  const {width: W, height: H} = useCfg();
  const tam = Math.min(W * 0.085, H * 0.05);
  return (
    <AbsoluteFill>
      <Fondo f={f + e.inicio} colores={colores} />
      <Transicion f={f} n={e.frames}>
        <AbsoluteFill style={{justifyContent: 'center', alignItems: 'center', flexDirection: 'column', gap: H * 0.03}}>
          <Icono svg={e.svg} tam={W * 0.26} f={f - 2} />
          <Frase e={e} f={f} fuente={fuente} tam={tam} ancho={W * 0.86} />
        </AbsoluteFill>
      </Transicion>
    </AbsoluteFill>
  );
};

const Numero: React.FC<{e: Escena; f: number; fuente: string; colores: string[]}> = ({e, f, fuente, colores}) => {
  const {width: W, height: H, fps} = useCfg();
  const s = spring({frame: f, fps, config: {damping: 10, stiffness: 120, mass: 0.9}});
  const titulo = (e.titulo || '').split(' ');
  return (
    <AbsoluteFill>
      <Fondo f={f + e.inicio} colores={colores} />
      <Transicion f={f} n={e.frames}>
        <AbsoluteFill style={{justifyContent: 'center', alignItems: 'center', flexDirection: 'column'}}>
          <div style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: 900, fontSize: Math.min(W * 0.62, H * 0.32), color: '#fff',
            lineHeight: 0.9, transform: `scale(${interpolate(s, [0, 1], [2.2, 1])})`, opacity: interpolate(f, [0, 3], [0, 1], clamp),
            textShadow: `0 0 ${W * 0.05}px rgba(120,180,255,0.8), 0 ${W * 0.015}px ${W * 0.03}px rgba(0,0,0,0.5)`}}>
            {e.numero}
          </div>
          <div style={{display: 'flex', gap: W * 0.025, flexWrap: 'wrap', justifyContent: 'center', width: W * 0.86, marginTop: H * 0.015}}>
            {titulo.map((w, i) => {
              const g = f - 8 - i * 4;
              return <span key={i} style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: 800, fontSize: W * 0.075, color: '#fff',
                opacity: interpolate(g, [0, 4], [0, 1], clamp), filter: `blur(${interpolate(g, [0, 5], [8, 0], clamp)}px)`,
                transform: `translateY(${interpolate(g, [0, 6], [W * 0.04, 0], clamp)}px)`}}>{w}</span>;
            })}
          </div>
          {e.svg ? <div style={{marginTop: H * 0.03}}><Icono svg={e.svg} tam={W * 0.16} f={f - 12} /></div> : null}
        </AbsoluteFill>
      </Transicion>
    </AbsoluteFill>
  );
};

// mind map: una línea entra desde la izquierda y se abre en ramas hacia cada cosa
const Lista: React.FC<{e: Escena; f: number; fuente: string; colores: string[]}> = ({e, f, fuente, colores}) => {
  const {width: W, height: H, fps} = useCfg();
  const items = e.items || [];
  const ox = W * 0.06, oy = H * 0.5;
  const bx = W * 0.24;
  const ys = items.map((_, i) => H * (0.5 + (i - (items.length - 1) / 2) * 0.12));
  const tronco = interpolate(f, [0, 8], [0, 1], clamp);
  return (
    <AbsoluteFill>
      <Fondo f={f + e.inicio} colores={colores} />
      <Transicion f={f} n={e.frames}>
        <svg width={W} height={H} style={{position: 'absolute'}}>
          <line x1={ox} y1={oy} x2={ox + (bx - ox) * tronco} y2={oy} stroke="#fff" strokeWidth={W * 0.006} strokeLinecap="round"
            style={{filter: `drop-shadow(0 0 ${W * 0.01}px rgba(140,190,255,0.9))`}} />
          {items.map((it, i) => {
            const fi = Math.max(8, Math.round((it.t - e.t0) * fps) - 4);
            const d = interpolate(f, [fi, fi + 7], [0, 1], clamp);
            const largo = 1000;
            const path = `M ${bx} ${oy} C ${bx + W * 0.08} ${oy}, ${bx + W * 0.03} ${ys[i]}, ${bx + W * 0.13} ${ys[i]}`;
            return <path key={i} d={path} fill="none" stroke="#fff" strokeWidth={W * 0.005} strokeLinecap="round"
              pathLength={largo} strokeDasharray={largo} strokeDashoffset={largo * (1 - d)}
              style={{filter: `drop-shadow(0 0 ${W * 0.008}px rgba(140,190,255,0.9))`}} />;
          })}
        </svg>
        {items.map((it, i) => {
          const fi = Math.max(10, Math.round((it.t - e.t0) * fps));
          const g = f - fi;
          return (
            <div key={i} style={{position: 'absolute', left: bx + W * 0.15, top: ys[i] - W * 0.055, height: W * 0.11, maxWidth: W * 0.58,
              display: 'flex', alignItems: 'center', gap: W * 0.03, opacity: interpolate(g, [0, 4], [0, 1], clamp),
              transform: `translateX(${interpolate(g, [0, 7], [W * 0.06, 0], {...clamp, easing: Easing.out(Easing.cubic)})}px)`,
              filter: `blur(${interpolate(g, [0, 5], [8, 0], clamp)}px)`}}>
              <span style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: 800, fontSize: Math.min(W * 0.07, (W * 0.4) / Math.max(4, it.texto.length) * 1.6), whiteSpace: 'nowrap',
                color: '#fff', textShadow: `0 ${W * 0.005}px ${W * 0.012}px rgba(0,0,0,0.5)`}}>{it.texto}</span>
              <Icono svg={it.svg} tam={W * 0.09} f={g} />
            </div>
          );
        })}
      </Transicion>
    </AbsoluteFill>
  );
};

// la palabra clave junto a la persona (sin fondo: se la sigue viendo)
const Junto: React.FC<{e: Escena; f: number; fuente: string}> = ({e, f, fuente}) => {
  const {width: W, height: H, fps} = useCfg();
  const n = e.frames;
  const izq = e.lado !== 'der';
  const s = spring({frame: f, fps, config: {damping: 13, stiffness: 170}});
  const sale = interpolate(f, [n - 6, n], [0, 1], clamp);
  const texto = (e.clave || '').toUpperCase();
  const tam = Math.min(W * 0.11, (W * 0.46) / Math.max(3, texto.length) * 1.65);
  return (
    <AbsoluteFill>
      <div style={{position: 'absolute', top: H * 0.40, [izq ? 'left' : 'right']: W * 0.05, width: W * 0.5,
        display: 'flex', flexDirection: 'column', alignItems: izq ? 'flex-start' : 'flex-end', gap: H * 0.01,
        opacity: interpolate(f, [0, 3], [0, 1], clamp) * (1 - sale),
        filter: `blur(${interpolate(f, [0, 6], [14, 0], clamp) + sale * 12}px)`,
        transform: `translateX(${(izq ? -1 : 1) * interpolate(s, [0, 1], [W * 0.25, 0])}px)`}}>
        <Icono svg={e.svg} tam={W * 0.12} f={f - 3} />
        <span style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: 900, fontSize: tam, color: '#fff', lineHeight: 1,
          textShadow: `0 0 ${tam * 0.3}px rgba(0,0,0,0.55), 0 ${tam * 0.05}px ${tam * 0.12}px rgba(0,0,0,0.7)`}}>{texto}</span>
      </div>
    </AbsoluteFill>
  );
};

// 13690 -> «13,690»
export const conComas = (v: number, dec = 0) => v.toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

// tarjeta que entra con rebote y se va encogiendo; sin fondo: se sigue viendo a la persona
const Flota: React.FC<{f: number; n: number; y: number; children: React.ReactNode}> = ({f, n, y, children}) => {
  const {height: H, fps} = useCfg();
  const s = spring({frame: f, fps, config: {damping: 12, stiffness: 170, mass: 0.8}});
  const sale = interpolate(f, [n - 6, n], [0, 1], {...clamp, easing: Easing.in(Easing.cubic)});
  return (
    <div style={{position: 'absolute', left: 0, right: 0, top: H * y, display: 'flex', justifyContent: 'center',
      transform: `translateY(${interpolate(s, [0, 1], [H * 0.08, 0])}px) scale(${interpolate(s, [0, 1], [0.55, 1]) * (1 - 0.35 * sale)})`,
      opacity: interpolate(f, [0, 3], [0, 1], clamp) * (1 - sale)}}>{children}</div>
  );
};

const Contador: React.FC<{e: Escena; f: number; fuente: string}> = ({e, f, fuente}) => {
  const {width: W} = useCfg();
  const k = interpolate(f, [2, Math.min(34, e.frames * 0.6)], [0, 1], {...clamp, easing: Easing.out(Easing.exp)});
  const dec = e.decimales || 0;
  const txt = `${e.prefijo || ''}${conComas((e.valor || 0) * k, dec)}${e.sufijo || ''}`;
  const final = `${e.prefijo || ''}${conComas(e.valor || 0, dec)}${e.sufijo || ''}`;
  const tam = Math.min(W * 0.125, (W * 0.58) / Math.max(4, final.length * 0.6));
  const fin = Math.exp(-Math.max(0, f - Math.min(34, e.frames * 0.6)) / 5) * (k >= 1 ? 1 : 0);
  return (
    <Flota f={f} n={e.frames} y={0.33}>
      <div style={{display: 'flex', alignItems: 'center', gap: W * 0.035, background: 'rgba(14,14,20,0.95)', borderRadius: W * 0.045,
        padding: `${W * 0.04}px ${W * 0.05}px`, boxShadow: `0 ${W * 0.02}px ${W * 0.06}px rgba(0,0,0,0.55)`, border: `${W * 0.003}px solid rgba(255,255,255,0.12)`}}>
        <div style={{width: W * 0.17, height: W * 0.17, flexShrink: 0, borderRadius: '50%', background: e.color || '#2f6bff', display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
          <Icono svg={e.svg} tam={W * 0.1} f={f - 3} brillo={false} />
        </div>
        <div style={{fontFamily: `'${fuente}', sans-serif`, color: '#fff', maxWidth: W * 0.62}}>
          <div style={{fontSize: tam, fontWeight: 900, lineHeight: 1.05, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap', transform: `scale(${1 + 0.07 * fin})`, transformOrigin: 'left center'}}>{txt}</div>
          {e.titulo ? <div style={{fontSize: Math.min(W * 0.05, (W * 0.58) / (e.titulo.length * 0.6)), fontWeight: 700, color: '#a9adbb', whiteSpace: 'nowrap', marginTop: W * 0.008}}>{e.titulo}</div> : null}
        </div>
      </div>
    </Flota>
  );
};

const Logo: React.FC<{e: Escena; f: number; fuente: string}> = ({e, f, fuente}) => {
  const {width: W, fps} = useCfg();
  const g = spring({frame: f, fps, config: {damping: 8, stiffness: 130, mass: 0.7}});
  return (
    <Flota f={f} n={e.frames} y={0.34}>
      <div style={{display: 'flex', flexDirection: 'column', alignItems: 'center', gap: W * 0.025}}>
        <div style={{width: W * 0.3, height: W * 0.3, borderRadius: W * 0.07, background: e.color || '#2f6bff', display: 'flex', alignItems: 'center', justifyContent: 'center',
          transform: `rotate(${interpolate(g, [0, 1], [-28, 0])}deg)`, boxShadow: `0 ${W * 0.02}px ${W * 0.05}px rgba(0,0,0,0.5)`, border: `${W * 0.008}px solid #fff`}}>
          <Icono svg={e.svg} tam={W * 0.18} f={f - 2} brillo={false} />
        </div>
        <span style={{fontFamily: `'${fuente}', sans-serif`, fontWeight: 900, fontSize: W * 0.075, color: '#fff', textShadow: `0 ${W * 0.006}px ${W * 0.02}px rgba(0,0,0,0.9)`}}>{e.clave}</span>
      </div>
    </Flota>
  );
};

// la palabra del tema, grande, con un marcador que se pinta por detrás
const Titulo: React.FC<{e: Escena; f: number; fuente: string}> = ({e, f, fuente}) => {
  const {width: W} = useCfg();
  const clave = (e.clave || '').toUpperCase();
  const tam = Math.min(W * 0.17, (W * 0.8) / Math.max(3, clave.length * 0.68));
  return (
    <Flota f={f} n={e.frames} y={0.3}>
      <div style={{display: 'flex', flexDirection: 'column', alignItems: 'center', fontFamily: `'${fuente}', sans-serif`, fontWeight: 900}}>
        {e.antes ? <span style={{fontSize: W * 0.058, color: '#fff', textShadow: `0 ${W * 0.004}px ${W * 0.02}px rgba(0,0,0,0.95)`, marginBottom: W * 0.012}}>{e.antes}</span> : null}
        <div style={{position: 'relative', padding: `${tam * 0.06}px ${tam * 0.22}px`}}>
          <div style={{position: 'absolute', inset: 0, background: '#ffe100', borderRadius: tam * 0.12, transformOrigin: 'left center', transform: `rotate(-1.6deg) scaleX(${interpolate(f, [3, 12], [0, 1], {...clamp, easing: Easing.out(Easing.cubic)})})`}} />
          <span style={{position: 'relative', fontSize: tam, lineHeight: 1.1, color: '#0c0c10', whiteSpace: 'nowrap', opacity: interpolate(f, [5, 9], [0, 1], clamp)}}>{clave}</span>
        </div>
      </div>
    </Flota>
  );
};

// un clip o una foto corta de lo que se nombra, a pantalla completa
const Inserto: React.FC<{e: Escena; f: number}> = ({e, f}) => {
  const {width: W} = useCfg();
  const src = staticFile(e.clip ? `${e.clip.base}/${String(1 + (f % e.clip.n)).padStart(5, '0')}.jpg` : e.src || '');
  const golpe = Math.exp(-f / 3.5);
  const [fx, fy] = e.foco || [0.5, 0.5];
  return (
    <AbsoluteFill style={{background: '#000', overflow: 'hidden'}}>
      {e.encaja ? <Img src={src} style={{position: 'absolute', width: '100%', height: '100%', objectFit: 'cover', transform: 'scale(1.2)', filter: `blur(${W * 0.03}px) brightness(0.6)`}} /> : null}
      <Img src={src} style={{position: 'absolute', width: '100%', height: '100%', objectFit: e.encaja ? 'contain' : 'cover', objectPosition: `${fx * 100}% ${fy * 100}%`,
        transform: `translate(${Math.sin(f * 2.9) * golpe * W * 0.02}px, 0) scale(${1.03 + 0.1 * (f / e.frames) + 0.2 * golpe})`, filter: golpe > 0.08 ? `blur(${golpe * 9}px)` : undefined}} />
      <AbsoluteFill style={{background: '#fff', opacity: interpolate(f, [0, 4], [0.7, 0], clamp)}} />
    </AbsoluteFill>
  );
};

export const Motion: React.FC<MotionProps> = (props) => {
  useFuentes(props.fuentes);
  const paso = Math.max(1, props.paso || 1);
  const frame = useCurrentFrame() * paso;
  const e = props.escenas.find((x) => frame >= x.inicio && frame < x.inicio + x.frames);
  if (!e) return <AbsoluteFill />;
  const f = frame - e.inicio;
  const fuente = props.fuente;
  const c = props.colores;
  // la esquina de 1 px sin pintar hace que TODOS los PNG salgan con transparencia (RGBA): si unos salen RGB y
  // otros RGBA, ffmpeg reinicia la capa a mitad y corre los tiempos. No se ve: debajo está el video.
  return (
    <AbsoluteFill style={{clipPath: 'polygon(1.5px 0, 100% 0, 100% 100%, 0 100%, 0 1.5px)'}}>
      <Cfg.Provider value={{fps: props.fps}}>
        {e.tipo === 'numero' ? <Numero e={e} f={f} fuente={fuente} colores={c} />
          : e.tipo === 'lista' ? <Lista e={e} f={f} fuente={fuente} colores={c} />
          : e.tipo === 'contador' ? <Contador e={e} f={f} fuente={fuente} />
          : e.tipo === 'logo' ? <Logo e={e} f={f} fuente={fuente} />
          : e.tipo === 'titulo' ? <Titulo e={e} f={f} fuente={fuente} />
          : e.tipo === 'inserto' ? <Inserto e={e} f={f} />
          : e.tipo === 'junto' ? <Junto e={e} f={f} fuente={fuente} />
          : <Tarjeta e={e} f={f} fuente={fuente} colores={c} />}
      </Cfg.Provider>
    </AbsoluteFill>
  );
};

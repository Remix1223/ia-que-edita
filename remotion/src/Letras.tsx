// Letras animadas para los AMV de Luna. Fondo TRANSPARENTE: Luna lo pone encima del video y luego
// vuelve a poner al personaje delante (palabras detrás del personaje).
import React, {useEffect, useState} from 'react';
import {AbsoluteFill, continueRender, delayRender, interpolate, spring, staticFile, useCurrentFrame,
  useVideoConfig, Easing} from 'remotion';

export type Palabra = {
  t0: number; t1: number; w: string;
  fuente: string; color: string; brillo: string; hueco: boolean; borde: boolean;
  peso?: number;             // grosor (fuentes variables: Cormorant, Playfair, Oswald, Nunito…)
  fuerza?: number;           // fuerza del brillo (las elegantes blancas brillan menos)
  pos?: {x: number; y: number; ancla: 'izq' | 'der'};   // palabra chica en una esquina (partes de cine)
  anim: 'rebote' | 'letras' | 'romper' | 'escribir' | '3d' | 'karaoke' | 'barrido' | 'parpadeo' | 'golpe' | 'deslizar';
  chica?: boolean;           // conector («de», «la»): más chica y en cursiva
  // combinación de DOS fuentes: una palabra pequeña con otra letra (cursiva sobre bloque o al revés)
  pequenaFuente?: string; pequenaColor?: string; pequenaPeso?: number; pequenaModo?: 'arriba' | 'cruzada';
  y: number;                 // 0..1 altura en pantalla
  pequena?: string;          // jerarquía: palabra pequeña encima de la grande
  linea?: string[];          // karaoke: la frase completa
  activa?: number;           // karaoke: índice de la palabra que se canta
};
export type Props = {
  width: number; height: number; fps: number; frames: number;
  fuentes: {nombre: string; archivo: string}[];
  palabras: Palabra[];
  escala?: number;
};

const useFuentes = (fuentes: Props['fuentes']) => {
  const [handle] = useState(() => delayRender('fuentes'));
  useEffect(() => {
    Promise.all(fuentes.map((f) => new FontFace(f.nombre, `url(${staticFile('fuentes/' + f.archivo)})`, {weight: '100 900'}).load()
      .then((ff) => document.fonts.add(ff)).catch(() => null)))
      .then(() => continueRender(handle));
  }, [fuentes, handle]);
};

const brilloCss = (c: string, fuerza = 1) =>
  `0 0 ${12 * fuerza}px ${c}, 0 0 ${28 * fuerza}px ${c}, 0 0 ${60 * fuerza}px ${c}`;

const tamano = (texto: string, W: number, H: number) => {
  const largo = Math.max(2, texto.length);
  return Math.min(H * 0.22, (W * 0.9) / (largo * 0.6));
};

// mide el ancho REAL del texto con su fuente, para que nunca se salga de la pantalla
const medir = (txt: string, fuente: string, tam: number, peso = 400) => {
  const c = document.createElement('canvas').getContext('2d');
  if (!c) return txt.length * tam * 0.62;
  c.font = `${peso} ${tam}px '${fuente}', Impact, sans-serif`;
  return c.measureText(txt).width;
};
const ajustar = (txt: string, fuente: string, tam: number, maximo: number, extra = 1.12, peso = 400) => {
  const ancho = medir(txt, fuente, tam, peso) * extra;
  return ancho > maximo ? tam * (maximo / ancho) : tam;
};

const Una: React.FC<{p: Palabra; t: number; escala: number}> = ({p, t, escala}) => {
  const {width: W, height: H, fps} = useVideoConfig();
  const f = Math.round((t - p.t0) * fps);
  const dur = p.t1 - p.t0;
  const resta = p.t1 - t;
  const salida = interpolate(resta, [0, 0.09], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
  // una frase (NO SOY NADIE) se parte en dos líneas por el espacio más centrado, como en los edits de películas
  const partes = p.w.trim().split(/\s+/);
  let lineas = [partes.join(' ')];
  if (partes.length > 1) {
    let mejor = 1;
    for (let k = 1; k < partes.length; k++) {
      const d = Math.abs(partes.slice(0, k).join(' ').length - partes.slice(k).join(' ').length);
      if (d < Math.abs(partes.slice(0, mejor).join(' ').length - partes.slice(mejor).join(' ').length)) mejor = k;
    }
    lineas = [partes.slice(0, mejor).join(' '), partes.slice(mejor).join(' ')];
  }
  const larga = lineas.reduce((a, b) => (b.length > a.length ? b : a), '');
  const tam = p.pos
    ? ajustar(larga, p.fuente, Math.min(H * 0.075, (W * 0.44) / (Math.max(2, larga.length) * 0.55)), W * 0.46, 1.1, p.peso ?? 400)
    : ajustar(larga, p.fuente, tamano(larga, W, H) * escala * (lineas.length > 1 ? 1.1 : 1),
      W * 0.92, 1.12, p.peso ?? 400) * (p.chica ? 0.6 : 1);
  const base: React.CSSProperties = {
    fontFamily: `'${p.fuente}', Impact, sans-serif`, fontSize: tam, lineHeight: 1.02, whiteSpace: 'nowrap',
    fontWeight: p.peso ?? 400,
    color: p.hueco ? 'transparent' : p.color,
    WebkitTextStroke: p.hueco ? `${Math.max(3, tam * 0.035)}px ${p.color}` : (p.borde ? `${tam * 0.03}px #000` : undefined),
    textShadow: brilloCss(p.brillo, p.fuerza ?? 1),
    letterSpacing: tam * 0.02,
  };
  const letras = Array.from(lineas.join('\n'));     // '\n' = salto de línea
  const pinta = (l: string, i: number, estilo?: React.CSSProperties) => (l === '\n' ? <br key={i} />
    : <span key={i} style={estilo}>{l === ' ' ? '\u00A0' : l}</span>);
  let contenido: React.ReactNode = lineas.flatMap((li, i) => (i ? [<br key={'b' + i} />, li] : [li]));
  let transform = '';
  let opacidad = salida;

  if (p.anim === 'rebote') {
    const s = spring({frame: f, fps, config: {damping: 9, stiffness: 180, mass: 0.6}});
    transform = `scale(${interpolate(s, [0, 1], [1.9, 1])})`;
    opacidad *= Math.min(1, f / 2 + 0.3);
  } else if (p.anim === 'letras') {          // entran letra por letra desde abajo
    contenido = letras.map((l, i) => {
      const s = spring({frame: f - i * 1.6, fps, config: {damping: 12, stiffness: 220}});
      return pinta(l, i, {display: 'inline-block', opacity: s,
        transform: `translateY(${(1 - s) * tam * 0.7}px) rotate(${(1 - s) * (i % 2 ? 12 : -12)}deg)`});
    });
  } else if (p.anim === 'escribir') {        // se escribe solo, con cursor
    const n = Math.min(letras.length, Math.floor(interpolate(t - p.t0, [0, Math.min(0.35, dur * 0.6)],
      [0, letras.length + 0.99], {extrapolateRight: 'clamp'})));
    contenido = <>{letras.slice(0, n).map((l, i) => pinta(l, i))}<span style={{opacity: n < letras.length && f % 6 < 3 ? 1 : 0}}>|</span></>;
  } else if (p.anim === 'romper') {          // entra con golpe y al salir las letras salen volando
    const s = spring({frame: f, fps, config: {damping: 14, stiffness: 260}});
    const r = interpolate(resta, [0, 0.16], [1, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
    transform = `scale(${interpolate(s, [0, 1], [0.4, 1])})`;
    opacidad = 1;
    contenido = letras.map((l, i) => {
      const ang = (i - letras.length / 2) * 0.55 + (i % 2 ? 0.4 : -0.3);
      return pinta(l, i, {display: 'inline-block', opacity: 1 - r * 0.9,
        transform: `translate(${Math.sin(ang) * r * W * 0.35}px, ${(-Math.cos(ang) * 0.5 + 0.8) * r * H * 0.25}px) rotate(${r * (i % 2 ? 160 : -140)}deg) scale(${1 - r * 0.4})`});
    });
  } else if (p.anim === '3d') {              // texto 3D: cae girando con sombra larga
    const s = spring({frame: f, fps, config: {damping: 13, stiffness: 140}});
    transform = `perspective(900px) rotateX(${interpolate(s, [0, 1], [85, 8])}deg) rotateY(${interpolate(s, [0, 1], [-25, -6])}deg)`;
    const sombra = Array.from({length: 14}, (_, i) => `${i + 1}px ${i + 1}px 0 rgba(0,0,0,${0.55 - i * 0.03})`).join(',');
    base.textShadow = `${sombra}, ${brilloCss(p.brillo, 0.8)}`;
  } else if (p.anim === 'barrido') {        // se descubre de izquierda a derecha (elegante)
    const k = interpolate(t - p.t0, [0, Math.min(0.32, dur * 0.5)], [0, 1], {extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic)});
    base.clipPath = `inset(-20% ${(1 - k) * 100}% -20% -5%)`;
    transform = `translateX(${(1 - k) * tam * 0.25}px)`;
  } else if (p.anim === 'parpadeo') {       // tubo de neón que se enciende titilando
    const patron = [0, 1, 0.2, 1, 0, 0, 1, 0.4, 1];
    opacidad *= f < patron.length ? patron[f] : 1;
    if (f < patron.length && patron[f] < 1) base.textShadow = 'none';
  } else if (p.anim === 'golpe') {          // entra desde muy grande y borroso, como un golpe de cámara
    const s = spring({frame: f, fps, config: {damping: 16, stiffness: 300}});
    transform = `scale(${interpolate(s, [0, 1], [2.8, 1])})`;
    base.filter = `blur(${interpolate(s, [0, 1], [14, 0])}px)`;
    opacidad *= Math.min(1, s * 1.6);
  } else if (p.anim === 'deslizar') {       // entra de lado, inclinada, y frena
    const s = spring({frame: f, fps, config: {damping: 15, stiffness: 210}});
    const lado = (Math.round(p.t0 * 10) % 2 ? 1 : -1);
    transform = `translateX(${(1 - s) * W * 0.6 * lado}px) skewX(${(1 - s) * -25 * lado}deg)`;
  } else if (p.anim === 'karaoke' && p.linea) {   // la frase completa; la palabra que se canta se ilumina
    const frase = p.linea.join('  ');
    const tk = ajustar(frase, p.fuente, H * 0.06 * escala, W * 0.9, 1.25 + p.linea.length * 0.02, p.peso ?? 400);
    const s = spring({frame: f, fps, config: {damping: 10, stiffness: 200}});
    return (
      <div style={{position: 'absolute', top: H * p.y, width: W, textAlign: 'center', opacity: salida,
        transform: 'translateY(-50%)', fontFamily: base.fontFamily, fontWeight: base.fontWeight, fontSize: tk, whiteSpace: 'nowrap'}}>
        {p.linea.map((w, i) => (
          <span key={i} style={{display: 'inline-block', marginLeft: tk * 0.22, marginRight: tk * 0.22,
            color: i === p.activa ? p.color : (i < (p.activa ?? 0) ? '#ffffff' : 'rgba(255,255,255,0.55)'),
            transform: i === p.activa ? `scale(${interpolate(s, [0, 1], [1, 1.25])})` : undefined,
            textShadow: i === p.activa ? brilloCss(p.brillo, 0.7) : '0 4px 14px rgba(0,0,0,0.9)'}}>{w}</span>
        ))}
      </div>
    );
  }
  if (p.pos) {                                // esquina: entra suave y se va suave, sin rebotes grandes
    const entra = interpolate(t - p.t0, [0, 0.25], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
    const lado: React.CSSProperties = p.pos.ancla === 'izq' ? {left: W * p.pos.x} : {right: W * (1 - p.pos.x)};
    return (
      <div style={{position: 'absolute', top: H * p.pos.y, ...lado, textAlign: p.pos.ancla === 'izq' ? 'left' : 'right',
        transform: `translateY(calc(-50% + ${(1 - entra) * 14}px))`, opacity: Math.min(entra, salida)}}>
        <div style={{...base, display: 'inline-block'}}>{contenido}</div>
      </div>
    );
  }
  return (
    <div style={{position: 'absolute', top: H * p.y, width: W, textAlign: 'center', transform: 'translateY(-50%)'}}>
      {p.pequena && p.pequenaModo !== 'cruzada' ? (
        <div style={{fontFamily: p.pequenaFuente ? `'${p.pequenaFuente}', serif` : base.fontFamily,
          fontWeight: p.pequenaPeso ?? base.fontWeight, fontSize: tam * (p.pequenaFuente ? 0.42 : 0.32),
          color: p.pequenaColor ?? '#fff', opacity: opacidad, whiteSpace: 'nowrap',
          letterSpacing: p.pequenaFuente ? 0 : tam * 0.08, textShadow: brilloCss(p.brillo, 0.4), marginBottom: tam * 0.02}}>{p.pequena}</div>
      ) : null}
      <div style={{position: 'relative', display: 'inline-block'}}>
        <div style={{...base, display: 'inline-block', transform, opacity: opacidad}}>{contenido}</div>
        {p.pequena && p.pequenaModo === 'cruzada' ? (   // cursiva cruzada ENCIMA de la palabra grande
          <div style={{position: 'absolute', left: -tam * 0.22, top: -tam * 0.42, whiteSpace: 'nowrap',
            fontFamily: `'${p.pequenaFuente ?? p.fuente}', cursive`, fontWeight: p.pequenaPeso ?? 400,
            fontSize: tam * 0.55, color: p.pequenaColor ?? '#fff', transform: `rotate(-8deg) scale(${Math.min(1, f / 4 + 0.4)})`,
            opacity: Math.min(opacidad, f / 4), textShadow: `0 4px 10px rgba(0,0,0,0.85), ${brilloCss(p.pequenaColor ?? '#fff', 0.35)}`}}>
            {p.pequena}</div>
        ) : null}
      </div>
    </div>
  );
};

export const Letras: React.FC<Props> = ({palabras, fuentes, escala}) => {
  useFuentes(fuentes);
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const t = frame / fps;
  const activas = palabras.filter((p) => p.t0 <= t && t < p.t1);
  return <AbsoluteFill style={{backgroundColor: 'transparent'}}>{activas.map((p, i) => <Una key={i} p={p} t={t} escala={escala ?? 1} />)}</AbsoluteFill>;
};

// para que no avise que Easing no se usa
export const _e = Easing.linear;

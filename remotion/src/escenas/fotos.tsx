// Escenas con fotos («Tendencias»): foto a pantalla completa con zoom lento, etiqueta negra, fuego abajo y golpe.
import React, {useLayoutEffect, useRef} from 'react';
import {Img, staticFile} from 'remotion';
import {AbsoluteFill, Fuente, PropsEscena, azar, cabe, clamp, enLineas, interpolate, rebote, suave, useMedidas} from './base';

const ruido = (x: number, y: number) => {
  const xi = Math.floor(x), yi = Math.floor(y), a = x - xi, b = y - yi;
  const s = (t: number) => t * t * (3 - 2 * t);
  const g = (i: number, j: number) => azar(i * 57.3 + j * 131.7);
  const p = g(xi, yi) + (g(xi + 1, yi) - g(xi, yi)) * s(a);
  const q = g(xi, yi + 1) + (g(xi + 1, yi + 1) - g(xi, yi + 1)) * s(a);
  return p + (q - p) * s(b);
};

/** Fuego hecho por código (ruido que sube), dibujado chico y estirado: no pesa y no usa ninguna imagen. */
export const Fuego: React.FC<{f: number; alto?: number; fuerza?: number}> = ({f, alto = 0.34, fuerza = 1}) => {
  const {W, H} = useMedidas();
  const ref = useRef<HTMLCanvasElement>(null);
  const cw = 108, ch = Math.max(24, Math.round((cw * H * alto) / W));
  useLayoutEffect(() => {
    const c = ref.current?.getContext('2d');
    if (!c) return;
    const im = c.createImageData(cw, ch);
    const t = f / 30;
    for (let y = 0; y < ch; y++) {
      const abajo = y / (ch - 1);                       // 0 arriba, 1 abajo
      for (let x = 0; x < cw; x++) {
        const n = 0.6 * ruido(x / 13, y / 17 + t * 2.3) + 0.28 * ruido(x / 6 + 40, y / 8 + t * 4) + 0.12 * ruido(x / 3 + 90, y / 4 + t * 6);
        const v = Math.max(0, Math.min(1, (abajo * 1.45 + n * 1.15 - 1.12) * fuerza));
        const k = 4 * (y * cw + x);
        im.data[k] = 255;
        im.data[k + 1] = Math.min(255, 40 + 215 * Math.pow(v, 1.5));
        im.data[k + 2] = Math.min(255, 150 * Math.pow(v, 5));
        im.data[k + 3] = 255 * Math.min(1, v * 1.5);
      }
    }
    c.putImageData(im, 0, 0);
  }, [f, ch, fuerza]);
  return (
    <AbsoluteFill>
      <div style={{position: 'absolute', left: 0, right: 0, bottom: 0, height: H * alto * 1.35,
        background: 'linear-gradient(to top, rgba(255,80,0,0.75) 0%, rgba(200,20,0,0.35) 45%, rgba(120,0,0,0) 100%)'}} />
      <canvas ref={ref} width={cw} height={ch} style={{position: 'absolute', left: 0, bottom: 0, width: W, height: H * alto,
        mixBlendMode: 'screen', filter: `blur(${W * 0.004}px)`}} />
      {Array.from({length: 26}, (_, i) => {             // chispas
        const vida = 45 + azar(i) * 50, k = ((f + azar(i + 50) * vida) % vida) / vida;
        const r = W * (0.0025 + 0.004 * azar(i + 9));
        return <div key={i} style={{position: 'absolute', width: r * 2, height: r * 2, borderRadius: '50%', background: '#ffc04a',
          boxShadow: `0 0 ${r * 4}px #ff7a00`, left: W * azar(i + 20) + Math.sin(f / 9 + i) * W * 0.02,
          bottom: H * alto * (0.25 + 1.25 * k), opacity: Math.sin(Math.PI * k) * 0.9}} />;
      })}
    </AbsoluteFill>
  );
};

export const Etiqueta: React.FC<{texto: string; f: number; fps: number; fuente: string; y?: number}> = ({texto, f, fps, fuente, y = 0.66}) => {
  const {W, H} = useMedidas();
  const lineas = enLineas(texto, 22);
  const largo = Math.max(...lineas.map((l) => l.length), 1);
  const tam = cabe('x'.repeat(largo), W * 0.8, W * 0.075, 0.6);
  const s = rebote(f, fps, 13, 190);
  return (
    <div style={{position: 'absolute', left: 0, right: 0, top: H * y, display: 'flex', justifyContent: 'center'}}>
      <div style={{background: '#000', color: '#fff', padding: `${tam * 0.32}px ${tam * 0.62}px`, fontFamily: Fuente(fuente), fontWeight: 800,
        fontSize: tam, lineHeight: 1.16, textAlign: 'center', transform: `scale(${interpolate(s, [0, 1], [0.6, 1])})`, opacity: suave(f, 0, 4, 0, 1)}}>
        {lineas.map((l, i) => <div key={i} style={{whiteSpace: 'nowrap'}}>{l}</div>)}
      </div>
    </div>
  );
};

/** foto: {src, foco / origen / encaja (los pone escenas.encuadre), etiqueta, fuego, golpe, zoom: [de, a], pulsos: [cuadros]} */
export const Foto: React.FC<PropsEscena> = ({e, f, fps, tema}) => {
  const {W} = useMedidas();
  const src = staticFile(e.src);
  const [de, a] = e.zoom || [1, 1.12];
  const k = f / Math.max(1, e.frames - 1);
  const pulso = (e.pulsos || []).reduce((m: number, p: number) => (f >= p ? Math.max(m, Math.exp(-(f - p) / 4)) : m), 0);
  const golpe = e.golpe ? Math.exp(-f / 4.5) : 0;
  const escala = de + (a - de) * k + 0.035 * pulso + 0.22 * golpe;
  const tiembla = golpe * W * 0.022;
  const [fx, fy] = e.foco || [0.5, 0.4];
  const [ox, oy] = e.origen || [0.5, 0.4];
  const mueve = `translate(${Math.sin(f * 2.7) * tiembla}px, ${Math.cos(f * 3.4) * tiembla}px) scale(${escala})`;
  return (
    <AbsoluteFill style={{background: '#000', overflow: 'hidden'}}>
      {e.encaja ? <Img src={src} style={{position: 'absolute', width: '100%', height: '100%', objectFit: 'cover', transform: 'scale(1.2)',
        filter: `blur(${W * 0.035}px) brightness(0.55)`}} /> : null}
      <Img src={src} style={{position: 'absolute', width: '100%', height: '100%', objectFit: e.encaja ? 'contain' : 'cover',
        objectPosition: `${fx * 100}% ${fy * 100}%`, transform: mueve, transformOrigin: `${ox * 100}% ${oy * 100}%`,
        filter: golpe > 0.05 ? `blur(${golpe * 7}px)` : undefined}} />
      <AbsoluteFill style={{background: 'radial-gradient(ellipse at center, rgba(0,0,0,0) 55%, rgba(0,0,0,0.5) 100%)'}} />
      {e.fuego ? <Fuego f={f} /> : null}
      {e.etiqueta ? <Etiqueta texto={e.etiqueta} f={f - 5} fps={fps} fuente={tema.fuente} /> : null}
      {e.golpe ? <AbsoluteFill style={{background: '#fff', opacity: interpolate(f, [0, 7], [0.95, 0], clamp)}} /> : null}
    </AbsoluteFill>
  );
};

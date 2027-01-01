// Lo común a todas las escenas de la biblioteca: medidas, fuentes, fondo y movimientos.
import React, {useEffect, useState} from 'react';
import {AbsoluteFill, Easing, continueRender, delayRender, interpolate, spring, staticFile, useVideoConfig} from 'remotion';

export const clamp = {extrapolateLeft: 'clamp' as const, extrapolateRight: 'clamp' as const};
export type Tema = {fondo: string[]; texto: string; acento: string; fuente: string; fuenteTitulo: string};
// una escena = su tipo + sus datos; los pone Luna (tools/escenas.py). «frames» es lo que dura.
export type DatosEscena = {tipo: string; frames: number; [k: string]: any};
export type PropsEscena = {e: DatosEscena; f: number; fps: number; tema: Tema};

export const useFuentesLuna = (fuentes: {nombre: string; archivo: string}[]) => {
  const [handle] = useState(() => delayRender('fuentes'));
  useEffect(() => {
    Promise.all(fuentes.map((x) => new FontFace(x.nombre, `url(${staticFile('fuentes/' + x.archivo)})`, {weight: '100 900'}).load()
      .then((ff) => document.fonts.add(ff)).catch(() => null))).then(() => continueRender(handle));
  }, [fuentes, handle]);
};

// pseudo-azar estable (el mismo cuadro siempre igual)
export const azar = (i: number) => {
  const x = Math.sin(i * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
};

/** Medidas: u = 1 % del lado corto, así la misma escena sirve en vertical, cuadrado y horizontal. */
export const useMedidas = () => {
  const {width: W, height: H} = useVideoConfig();
  return {W, H, u: Math.min(W, H) / 100, vertical: H > W};
};

export const rebote = (f: number, fps: number, damping = 11, stiffness = 150) =>
  spring({frame: f, fps, config: {damping, stiffness, mass: 0.8}});
export const suave = (f: number, a: number, b: number, x: number, y: number) =>
  interpolate(f, [a, b], [x, y], {...clamp, easing: Easing.out(Easing.cubic)});

/** El tamaño de letra más grande con el que «texto» cabe en «ancho» (en una línea) sin pasar de «maximo». */
export const cabe = (texto: string, ancho: number, maximo: number, proporcion = 0.62) =>
  Math.min(maximo, ancho / Math.max(1, texto.length * proporcion));

/** Parte un texto en líneas de «max» letras como mucho, sin cortar palabras. */
export const enLineas = (texto: string, max: number) => {
  const out: string[] = [];
  for (const w of texto.split(/\s+/).filter(Boolean)) {
    if (out.length && (out[out.length - 1] + ' ' + w).length <= max) out[out.length - 1] += ' ' + w;
    else out.push(w);
  }
  return out;
};

export const Fuente = (nombre: string) => `'${nombre}', 'Arial Black', sans-serif`;
export {AbsoluteFill, Easing, interpolate};

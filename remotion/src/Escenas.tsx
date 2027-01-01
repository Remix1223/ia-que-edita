// Biblioteca de escenas de Luna. Cada video es una lista de escenas con sus datos (tools/escenas.py): la IA solo
// elige y rellena, nunca escribe animaciones. Para añadir una: su componente en escenas/ y su línea en ESCENAS.
import React from 'react';
import {useCurrentFrame} from 'remotion';
import {AbsoluteFill, DatosEscena, PropsEscena, Tema, useFuentesLuna} from './escenas/base';
import {Foto} from './escenas/fotos';
import {Buscador, Cta, Cuadricula, Frase, Mapa, Numero, SobreClip, Titulo} from './escenas/explica';

export const ESCENAS: Record<string, React.FC<PropsEscena>> = {foto: Foto, titulo: Titulo, numero: Numero, buscador: Buscador, mapa: Mapa,
  cuadricula: Cuadricula, clip: SobreClip, frase: Frase, cta: Cta};

export type EscenasProps = {width: number; height: number; fps: number; frames: number;
  fuentes: {nombre: string; archivo: string}[]; tema: Tema; escena: DatosEscena | null};

/** UNA escena por render: cada una es un clip aparte en la línea de tiempo y solo se rehace la que cambia. */
export const Escenas: React.FC<EscenasProps> = (p) => {
  useFuentesLuna(p.fuentes);
  const f = useCurrentFrame();
  const C = p.escena ? ESCENAS[p.escena.tipo] : null;
  return <AbsoluteFill style={{background: '#000'}}>{C && p.escena ? <C e={p.escena} f={f} fps={p.fps} tema={p.tema} /> : null}</AbsoluteFill>;
};

import React from 'react';
import {Composition} from 'remotion';
import {Letras, Props} from './Letras';
import {Motion, MotionProps} from './Motion';

const defecto: Props = {width: 1080, height: 1920, fps: 30, frames: 90, fuentes: [], palabras: []};
const defectoMotion: MotionProps = {width: 1080, height: 1920, fps: 30, frames: 90, fuentes: [], fuente: 'sans-serif',
  colores: ['#0b1a6b', '#1f3fd1'], escenas: []};

export const Root: React.FC = () => (
  <>
    <Composition
      id="Letras"
      component={Letras}
      defaultProps={defecto}
      width={1080}
      height={1920}
      fps={30}
      durationInFrames={90}
      calculateMetadata={({props}) => ({
        width: props.width, height: props.height, fps: props.fps, durationInFrames: Math.max(1, props.frames),
      })}
    />
    <Composition
      id="Motion"
      component={Motion}
      defaultProps={defectoMotion}
      width={1080}
      height={1920}
      fps={30}
      durationInFrames={90}
      calculateMetadata={({props}) => {
        const paso = Math.max(1, props.paso || 1);
        return {width: props.width, height: props.height, fps: props.fps / paso,
          durationInFrames: Math.max(1, Math.ceil(props.frames / paso))};
      }}
    />
  </>
);

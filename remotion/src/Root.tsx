import React from 'react';
import {Composition} from 'remotion';
import {Letras, Props} from './Letras';

const defecto: Props = {width: 1080, height: 1920, fps: 30, frames: 90, fuentes: [], palabras: []};

export const Root: React.FC = () => (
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
);

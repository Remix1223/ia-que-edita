// Dibuja varias escenas con UN solo Chrome (abrirlo es lo lento). Uso: node render_escenas.mjs <paquete> <trabajos.json>
// trabajos.json: {concurrencia, trabajos: [{props, salida, foto?: cuadro}]}   Imprime «P 0.42» con el avance.
import {openBrowser, renderMedia, renderStill, selectComposition} from '@remotion/renderer';
import {readFileSync} from 'node:fs';

const [, , serveUrl, archivo] = process.argv;
const {trabajos, concurrencia} = JSON.parse(readFileSync(archivo, 'utf-8'));
const total = trabajos.reduce((s, t) => s + (t.foto === undefined ? t.props.frames : 1), 0);
let hechos = 0;
const browser = await openBrowser('chrome', {logLevel: 'error'});
try {
  for (const t of trabajos) {
    const comun = {serveUrl, inputProps: t.props, puppeteerInstance: browser, logLevel: 'error'};
    const composition = await selectComposition({...comun, id: 'Escenas'});
    if (t.foto !== undefined) {
      await renderStill({...comun, composition, output: t.salida, frame: t.foto, imageFormat: 'jpeg'});
      hechos += 1;
    } else {
      let ult = -1;
      await renderMedia({...comun, composition, codec: 'h264', outputLocation: t.salida, imageFormat: 'jpeg', jpegQuality: 88, crf: 17,
        x264Preset: 'veryfast', muted: true, concurrency: concurrencia, pixelFormat: 'yuv420p',
        onProgress: ({renderedFrames}) => {
          const p = Math.floor((100 * (hechos + renderedFrames)) / total);
          if (p !== ult) console.log('P ' + (ult = p) / 100);
        }});
      hechos += t.props.frames;
    }
    console.log('P ' + hechos / total);
  }
} finally {
  await browser.close({silent: true});
}

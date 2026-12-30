import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const $ = (id) => document.getElementById(id);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const API = (typeof window.__MODSTUDIO_API === 'string') ? window.__MODSTUDIO_API : '';
const apiUrl = (p) => (/^(https?:|data:|blob:)/.test(p) ? p : API + p);

const state = {
  sid: null,
  engineReady: false,
  previewPendingSid: false,
  engineErrorShown: false,
  meta: {},
  bounds: null,
  layers: [],
  meshMaterialNames: [],
  meshMaterials: [],
  mdfMaterials: [],
  textures: [],
  selectedLayerId: null,
  cel: { enabled: false, thickness: 7.5, steps: 3, shadow: 0.35, outlineColor: '#000000' },
  warnings: [],
  rootGroup: null,
  materialsByKey: new Map(),
  gradientTexture: null,
  outlineMaterial: null,
  scene: null, camera: null, renderer: null, controls: null,
  selectedFiles: [],
  busy: false,
  nativeMode: false,
  syncAllMaterials: false,
  panelCollapsed: false,
  panelHeights: {},
  electroplateEnabled: false,
  electroplateExplicit: false,
  skeletons: [],
  skeleton: '',
  builtinCel: false,
  celReasons: [],
  lighting: {
    key: 2.0, fill: 0.8, rim: 0.8, hemi: 0.6, env: 1.4, exposure: 1.15,
    keyColor: '#fff4e6', fillColor: '#bfd4ff', rimColor: '#ffffff',
    hemiSky: '#ffffff', hemiGround: '#3a3f45',
  },
};

// ------------------------------------------------------------------ three ---
function applyLighting() {
  const L = state.lighting || {};
  const l = state.lights;
  if (l) {
    l.hemi.color.set(L.hemiSky || '#ffffff');
    l.hemi.groundColor.set(L.hemiGround || '#3a3f45');
    l.hemi.intensity = Number(L.hemi);
    l.key.color.set(L.keyColor || '#fff4e6');
    l.key.intensity = Number(L.key);
    l.fill.color.set(L.fillColor || '#bfd4ff');
    l.fill.intensity = Number(L.fill);
    l.rim.color.set(L.rimColor || '#ffffff');
    l.rim.intensity = Number(L.rim);
  }
  if (state.renderer) state.renderer.toneMappingExposure = Number(L.exposure) || 1.0;
  for (const group of state.materialsByKey.values()) {
    for (const mat of [group.std, group.toon]) {
      if (mat && 'envMapIntensity' in mat) mat.envMapIntensity = Number(L.env) || 1.4;
    }
  }
}

function initThree() {
  const canvas = $('canvas');
  // 优先用 WebGL1：App 的 WebView 驱动对 WebGL2/PBR 着色器兼容性差，参考 App 也是简单 WebGL 渲染。
  const glAttrs = { alpha: true, antialias: true, powerPreference: 'high-performance' };
  let gl1 = null;
  try {
    gl1 = canvas.getContext('webgl', glAttrs) || canvas.getContext('experimental-webgl', glAttrs);
  } catch (e) {
    gl1 = null;
  }
  const renderer = gl1
    ? new THREE.WebGLRenderer({ canvas, context: gl1, alpha: true, antialias: true })
    : new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
  state.renderer = renderer;

  const scene = new THREE.Scene();
  state.scene = scene;
  state.envCube = makeStudioEnvCube();
  const camera = new THREE.PerspectiveCamera(35, 1, 0.01, 1000);
  camera.position.set(0, 1, 2);
  state.camera = camera;

  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.screenSpacePanning = true;
  state.controls = controls;

  const hemi = new THREE.HemisphereLight(0xffffff, 0x3a3f45, 0.6);
  scene.add(hemi);
  const key = new THREE.DirectionalLight(0xfff4e6, 2.0);
  key.position.set(4, 8, 6);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xbfd4ff, 0.8);
  fill.position.set(-5, 3, -4);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(0xffffff, 0.8);
  rim.position.set(-2, 5, -7);
  scene.add(rim);
  state.lights = { hemi, key, fill, rim };
  applyLighting();

  // 不使用 PMREM/RoomEnvironment：它会在部分 WebView 上编译出大量重型着色器并导致画布空白。
  if (renderer.debug && typeof renderer.debug === 'object') {
    renderer.debug.onShaderError = (gl, program, vs, fs) => {
      const log = gl.getProgramInfoLog(program) || gl.getShaderInfoLog(vs) || gl.getShaderInfoLog(fs) || '';
      console.error('shader error', log);
      switchToBasicMaterials(log || '着色器编译失败');
    };
  }
  canvas.addEventListener('webglcontextlost', (e) => {
    e.preventDefault();
    showRenderError('WebGL 上下文丢失，模型无法绘制');
  });

  // One shared 1D toon ramp. Updated live from the cel controls.
  const grad = new THREE.DataTexture(new Uint8Array(64 * 4), 64, 1, THREE.RGBAFormat);
  grad.minFilter = THREE.NearestFilter;
  grad.magFilter = THREE.NearestFilter;
  grad.generateMipmaps = false;
  grad.colorSpace = THREE.NoColorSpace;
  state.gradientTexture = grad;
  updateGradient();

  state.outlineMaterial = new THREE.ShaderMaterial({
    uniforms: {
      uThickness: { value: state.cel.thickness / 1000 },
      uColor: { value: new THREE.Color(state.cel.outlineColor) },
    },
    vertexShader: `
      uniform float uThickness;
      void main() {
        vec3 n = normalize(normalMatrix * normal);
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        mv.xyz += n * uThickness;
        gl_Position = projectionMatrix * mv;
      }
    `,
    fragmentShader: `
      uniform vec3 uColor;
      void main() { gl_FragColor = vec4(uColor, 1.0); }
    `,
    side: THREE.BackSide,
    depthWrite: true,
  });

  const resize = () => {
    const host = $('viewport');
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  };
  new ResizeObserver(resize).observe($('viewport'));
  window.addEventListener('resize', resize);

  const loop = () => {
    requestAnimationFrame(loop);
    controls.update();
    renderer.render(scene, camera);
  };
  loop();
}

function updateGradient() {
  const tex = state.gradientTexture;
  if (!tex) return;
  const data = tex.image.data;
  const steps = clamp(Math.round(state.cel.steps), 2, 8);
  const shadow = clamp(state.cel.shadow, 0.01, 0.95);
  for (let i = 0; i < 64; i++) {
    const t = i / 63;
    const band = Math.min(steps - 1, Math.floor(t * steps));
    const v = shadow + (1 - shadow) * (steps > 1 ? band / (steps - 1) : 1);
    const c = Math.round(clamp(v, 0, 1) * 255);
    data[i * 4] = c; data[i * 4 + 1] = c; data[i * 4 + 2] = c; data[i * 4 + 3] = 255;
  }
  tex.needsUpdate = true;
}

// ----------------------------------------------------------- materials ------
function propValue(entry, name, fallback) {
  const arr = entry && entry.properties ? entry.properties[name] : null;
  if (Array.isArray(arr) && arr.length) {
    const v = Number(arr[0]);
    return Number.isFinite(v) ? v : fallback;
  }
  return fallback;
}

function makeStudioEnvCube() {
  const size = 256;
  // 中性偏冷的工作室环境：香槟金/黄金/深金依靠自身贴图呈现颜色，不再被橙色环境染成铜色。
  const defs = [
    { top: '#f2f5f8', mid: '#a9b4c0', bottom: '#2b333d', spots: [[0.28, 0.22, '#ffffff', 0.55], [0.76, 0.62, '#fff2dc', 0.35]] },
    { top: '#d7dde4', mid: '#7b8794', bottom: '#1b222b', spots: [[0.70, 0.30, '#fff7e8', 0.45], [0.25, 0.65, '#e8f0ff', 0.30]] },
    { top: '#ffffff', mid: '#e8eef5', bottom: '#8e9aa8', spots: [[0.50, 0.35, '#ffffff', 0.70]] },
    { top: '#232a32', mid: '#12171d', bottom: '#050709', spots: [] },
    { top: '#f5f7fa', mid: '#b8c2cd', bottom: '#343d48', spots: [[0.42, 0.25, '#ffffff', 0.60], [0.80, 0.55, '#fff4e2', 0.35]] },
    { top: '#aeb7c1', mid: '#5a636e', bottom: '#10151b', spots: [[0.35, 0.55, '#e9f2ff', 0.40]] },
  ];
  const faces = defs.map((d) => {
    const c = document.createElement('canvas');
    c.width = c.height = size;
    const g = c.getContext('2d');
    const grad = g.createLinearGradient(0, 0, 0, size);
    grad.addColorStop(0, d.top);
    grad.addColorStop(0.55, d.mid);
    grad.addColorStop(1, d.bottom);
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    for (const [sx, sy, color, radius] of d.spots) {
      const rg = g.createRadialGradient(size * sx, size * sy, 2, size * sx, size * sy, size * radius);
      rg.addColorStop(0, color);
      rg.addColorStop(0.22, color);
      rg.addColorStop(1, 'rgba(255,255,255,0)');
      g.fillStyle = rg;
      g.fillRect(0, 0, size, size);
    }
    return c;
  });
  const tex = new THREE.CubeTexture(faces);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

function applyEntryToThree(entry) {
  if (!entry) return;
  const group = state.materialsByKey.get(entry.key);
  if (!group) return;
  const elecOn = !!state.electroplateEnabled;
  const metal = elecOn ? clamp(propValue(entry, 'Metallic_Param', 0), 0, 1) : 0.12;
  const rough = elecOn ? clamp(propValue(entry, 'Blend_roughness', 0.65), 0, 1) : 0.6;
  const emis = clamp(propValue(entry, 'Emissive_intensity', 0), 0, 5);
  const film = elecOn ? clamp(propValue(entry, 'Film_Blend', 0), 0, 1) : 0;
  const baseColor = new THREE.Color(entry.previewColor || '#8d99a8');
  const scol = entry.properties && entry.properties.S_col_R;
  const specColor = new THREE.Color(0xffffff);
  const tintColor = new THREE.Color(0xffffff);
  if (Array.isArray(scol) && scol.length >= 3) {
    specColor.setRGB(clamp(Number(scol[0]) || 0, 0, 1), clamp(Number(scol[1]) || 0, 0, 1), clamp(Number(scol[2]) || 0, 0, 1));
    tintColor.copy(specColor);
  }
  const ecol = entry.properties && entry.properties.Emissive_color;
  const emisColor = new THREE.Color(0xffffff);
  if (Array.isArray(ecol) && ecol.length >= 3) {
    emisColor.setRGB(clamp(Number(ecol[0]) || 0, 0, 1), clamp(Number(ecol[1]) || 0, 0, 1), clamp(Number(ecol[2]) || 0, 0, 1));
  }
  const baseEnabled = entry.baseMapEnabled !== false;
  const reflectEnabled = elecOn && entry.reflectionEnabled !== false;
  const baseBrightness = Number.isFinite(Number(entry.baseMapBrightness)) ? Number(entry.baseMapBrightness) : 1;
  const reflectStrength = Number.isFinite(Number(entry.reflectionStrength)) ? Number(entry.reflectionStrength) : 1;
  const reflect = clamp((metal * 0.12 + film * 0.05) * reflectStrength, 0, 1);
  for (const mat of [group.std, group.toon]) {
    if (!mat) continue;
    const wantSide = materialSideForEntry(entry);
    if (mat.side !== wantSide) { mat.side = wantSide; mat.needsUpdate = true; }
    const wantAlpha = materialAlphaTestForEntry(entry);
    if (mat.alphaTest !== wantAlpha) { mat.alphaTest = wantAlpha; mat.needsUpdate = true; }
    if ('metalness' in mat) mat.metalness = metal;
    if ('roughness' in mat) mat.roughness = rough;
    if ('clearcoat' in mat) mat.clearcoat = film;
    if ('clearcoatRoughness' in mat) mat.clearcoatRoughness = 0.25;
    if (mat.color) {
      if (group.textureLoaded && baseEnabled) {
        // 有基础贴图时颜色层用白色，保留贴图原色。
        // 之前 Toon 材质用 S_col_R（高光/基色 tint）乘贴图，帝皇驹的暗红 tint 会把整只模型染成暗红。
        mat.color.setScalar(baseBrightness);
      } else {
        mat.color.copy(baseColor);
      }
    }
    const baseTex = (baseEnabled && group.baseTexture) ? group.baseTexture : null;
    if (mat.map !== baseTex) { mat.map = baseTex; mat.needsUpdate = true; }
    // 暂不使用独立 EmissiveMap：部分 mod（帝皇驹）的 Emissive_color 与 EmissiveMap 组合会把青色发光染成红色。
    const emisTex = group.emissiveTexture || null;
    if ('emissiveMap' in mat && mat.emissiveMap !== emisTex) { mat.emissiveMap = emisTex; mat.needsUpdate = true; }
    const normalTex = (reflectEnabled && group.normalTexture) ? group.normalTexture : null;
    if ('normalMap' in mat && mat.normalMap !== normalTex) {
      mat.normalMap = normalTex;
      if (mat.normalScale) mat.normalScale.set(0.65, 0.65);
      mat.needsUpdate = true;
    }
    if (mat.emissive) {
      if (group.emissiveTexture) {
        mat.emissive.setRGB(1, 1, 1);
        mat.emissiveIntensity = (mat === group.toon) ? emis * 0.65 : emis;
      } else {
        mat.emissive.setRGB(1, 1, 1);
        mat.emissiveIntensity = 0;
      }
    }
    if (mat === group.toon && 'gradientMap' in mat) mat.gradientMap = state.gradientTexture;
    if ('shininess' in mat) {
      mat.shininess = Math.max(4, (1 - rough) * 240);
      if (mat.specular) mat.specular.copy(specColor);
    }
    if ('envMap' in mat && state.envCube) {
      if (mat.envMap !== state.envCube) mat.envMap = state.envCube;
      if ('reflectivity' in mat) mat.reflectivity = reflectEnabled ? reflect : 0;
      if ('combine' in mat) mat.combine = THREE.AddOperation;
      if ('envMapIntensity' in mat) {
        mat.envMapIntensity = reflectEnabled
          ? (((state.lighting && state.lighting.env) || 1.4) * reflectStrength)
          : (elecOn ? 0 : 0.1);
      }
    }
    mat.needsUpdate = true;
  }
}

let renderFallbackLevel = 0;

function switchToBasicMaterials(reason) {
  // 0 = PBR Standard；着色器失败后 -> Phong；再失败 -> Basic。
  if (renderFallbackLevel >= 2) return;
  renderFallbackLevel += 1;
  const usePhong = renderFallbackLevel === 1;
  for (const group of state.materialsByKey.values()) {
    const map = (group.std && group.std.map) || (group.toon && group.toon.map) || null;
    const color = group.std && group.std.color ? group.std.color.clone() : new THREE.Color(0xffffff);
    if (usePhong) {
      const ph = new THREE.MeshPhongMaterial({
        color, specular: new THREE.Color(0xffffff), shininess: 60, map,
        envMap: state.envCube, side: THREE.DoubleSide, transparent: false,
      });
      group.std = ph;
      group.toon = new THREE.MeshToonMaterial({
        color, gradientMap: state.gradientTexture, map,
        side: THREE.DoubleSide, transparent: false,
      });
    } else {
      group.std = new THREE.MeshBasicMaterial({ color, map, side: THREE.DoubleSide, transparent: false });
      group.toon = new THREE.MeshBasicMaterial({ color, map, side: THREE.DoubleSide, transparent: false });
    }
    const e = group.entry;
    if (e) applyEntryToThree(e);
  }
  for (const layer of state.layers) {
    if (layer._mesh) layer._mesh.material = getMaterialForLayer(layer);
  }
  if (renderFallbackLevel === 2) {
    showRenderError('当前 WebGL 不支持高级着色器，已切换基础材质（贴图仍显示）：' + String(reason || '').slice(0, 200));
  }
}

let texDecoderPromise = null;
async function getTexDecoder() {
  if (!texDecoderPromise) {
    texDecoderPromise = import('./vendor/index.mjs').then(async (m) => {
      await m.initialize({ wasmPath: new URL('./vendor/', location.href).href });
      return m;
    }).catch((e) => { texDecoderPromise = null; throw e; });
  }
  return texDecoderPromise;
}

async function decodeTexRawData(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes.length < 16 || bytes[0] !== 0x54 || bytes[1] !== 0x58 || bytes[2] !== 0x57 || bytes[3] !== 0x31) {
    throw new Error('贴图数据格式错误');
  }
  const dv = new DataView(buffer);
  const width = dv.getUint32(4, true);
  const height = dv.getUint32(8, true);
  const fmt = dv.getUint32(12, true);
  const data = bytes.subarray(16);
  const m = await getTexDecoder();
  let bgra = null;
  if (fmt === 71 || fmt === 72) bgra = await m.decode_bc1(data, width, height);
  else if (fmt === 77 || fmt === 78) bgra = await m.decode_bc3(data, width, height);
  else if (fmt === 98 || fmt === 99) bgra = await m.decode_bc7(data, width, height);
  else throw new Error('不支持的贴图格式 ' + fmt);
  if (!bgra) throw new Error('BC 贴图解码失败');
  const rgba = new Uint8ClampedArray(width * height * 4);
  for (let i = 0, n = width * height; i < n; i++) {
    const s = i * 4;
    rgba[s] = bgra[s + 2];
    rgba[s + 1] = bgra[s + 1];
    rgba[s + 2] = bgra[s];
    rgba[s + 3] = bgra[s + 3];
  }
  return { width, height, rgba };
}

async function decodeTexRaw(buffer) {
  const d = await decodeTexRawData(buffer);
  const canvas = document.createElement('canvas');
  canvas.width = d.width;
  canvas.height = d.height;
  canvas.getContext('2d').putImageData(new ImageData(d.rgba, d.width, d.height), 0, 0);
  return canvas;
}

// 颜色贴图的 alpha 往往是遮罩/权重，不是透明度。Canvas 上传到 WebGL 时若带低 alpha，
// 浏览器会预乘 alpha 把 RGB 压黑，导致金色贴图变成黑金噪点；非 alpha-test 材质强制 opaque。
async function decodeTexRawOpaque(buffer) {
  const d = await decodeTexRawData(buffer);
  for (let i = 3; i < d.rgba.length; i += 4) d.rgba[i] = 255;
  const canvas = document.createElement('canvas');
  canvas.width = d.width;
  canvas.height = d.height;
  canvas.getContext('2d').putImageData(new ImageData(d.rgba, d.width, d.height), 0, 0);
  return canvas;
}

function buildNormalCanvas(rgba, width, height) {
  // RE Engine NRMR_NRRTMap：R/G 为切线空间法线 XY，B 不是 Z；按单位法线重建 B。
  const out = new Uint8ClampedArray(width * height * 4);
  for (let i = 0, n = width * height; i < n; i++) {
    const s = i * 4;
    const nx = rgba[s] / 127.5 - 1;
    const ny = rgba[s + 1] / 127.5 - 1;
    let nz = 1 - nx * nx - ny * ny;
    nz = nz > 0 ? Math.sqrt(nz) : 0;
    out[s] = (nx * 0.5 + 0.5) * 255;
    out[s + 1] = (ny * 0.5 + 0.5) * 255;
    out[s + 2] = nz * 255;
    out[s + 3] = 255;
  }
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  canvas.getContext('2d').putImageData(new ImageData(out, width, height), 0, 0);
  return canvas;
}

async function loadNormalTexture(entry, group) {
  if (!entry || !entry.normalTextureUrl || !group || group.normalLoading || group.normalLoaded) return;
  group.normalLoading = true;
  try {
    const res = await fetch(entry.normalTextureUrl);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const ct = (res.headers.get('content-type') || '').toLowerCase();
    let tex;
    if (ct.includes('x-mhr-tex')) {
      const d = await decodeTexRawData(await res.arrayBuffer());
      tex = new THREE.CanvasTexture(buildNormalCanvas(d.rgba, d.width, d.height));
    } else {
      const blobUrl = URL.createObjectURL(await res.blob());
      try {
        tex = await new Promise((resolve, reject) => {
          new THREE.TextureLoader().load(blobUrl, resolve, undefined, reject);
        });
      } finally {
        URL.revokeObjectURL(blobUrl);
      }
    }
    tex.colorSpace = THREE.NoColorSpace;
    tex.flipY = true;
    tex.wrapS = THREE.RepeatWrapping; tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(8, state.renderer.capabilities.getMaxAnisotropy());
    try { tex.generateMipmaps = true; tex.minFilter = THREE.LinearMipmapLinearFilter; tex.magFilter = THREE.LinearFilter; } catch (e) {}
    group.normalTexture = tex;
    group.normalLoaded = true;
    applyEntryToThree(entry);
  } catch (e) {
    console.warn('normal map load failed', entry.normalTextureUrl, e);
  } finally {
    group.normalLoading = false;
  }
}

async function loadEntryTexture(entry) {
  if (!entry || !entry.textureUrl) return;
  const group = state.materialsByKey.get(entry.key);
  if (!group || group.textureLoading || group.textureLoaded) return;
  group.textureLoading = true;
  const url = entry.textureUrl;
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const ct = (res.headers.get('content-type') || '').toLowerCase();
    let tex;
    if (ct.includes('x-mhr-tex')) {
      const canAlpha = materialAlphaTestForEntry(entry) > 0;
      const canvas = canAlpha ? await decodeTexRaw(await res.arrayBuffer()) : await decodeTexRawOpaque(await res.arrayBuffer());
      entry.textureUrl = canvas.toDataURL('image/png');
      tex = new THREE.CanvasTexture(canvas);
      const layer = selectedLayer();
      if (layer && state.meshMaterials[Number(layer.materialIndex)] === entry) updateMaterialPanel();
    } else {
      const blobUrl = URL.createObjectURL(await res.blob());
      try {
        tex = await new Promise((resolve, reject) => {
          new THREE.TextureLoader().load(blobUrl, resolve, undefined, reject);
        });
      } finally {
        URL.revokeObjectURL(blobUrl);
      }
    }
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.flipY = true;
    tex.wrapS = THREE.RepeatWrapping; tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(8, state.renderer.capabilities.getMaxAnisotropy());
    // 图集贴图的 alpha 区含大量颜色，mipmap 会跨 UV 岛串色成黑金噪点；基础贴图直接用线性采样保色。
    try { tex.generateMipmaps = false; tex.minFilter = THREE.LinearFilter; tex.magFilter = THREE.LinearFilter; } catch (e) {}
    group.baseTexture = tex;
    group.textureLoaded = true;
    applyEntryToThree(entry);
    await loadNormalTexture(entry, group);
    await loadEmissiveTexture(entry, group);
  } catch (e) {
    console.warn('texture load failed', url, e);
  } finally {
    group.textureLoading = false;
  }
}

async function loadEmissiveTexture(entry, group) {
  if (!entry || !group || group.emissiveLoading || group.emissiveLoaded) return;
  const b = (entry.textureBindings || []).find(x => x && x.type && /emissive/i.test(x.type) && x.url);
  if (!b) return;
  group.emissiveLoading = true;
  try {
    const res = await fetch(b.url);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const ct = (res.headers.get('content-type') || '').toLowerCase();
    let tex;
    if (ct.includes('x-mhr-tex')) {
      const canvas = await decodeTexRawOpaque(await res.arrayBuffer());
      tex = new THREE.CanvasTexture(canvas);
    } else {
      const blobUrl = URL.createObjectURL(await res.blob());
      try {
        tex = await new Promise((resolve, reject) => {
          new THREE.TextureLoader().load(blobUrl, resolve, undefined, reject);
        });
      } finally { URL.revokeObjectURL(blobUrl); }
    }
    tex.colorSpace = THREE.SRGBColorSpace;
    // 与基础贴图一致使用 flipY=true；之前的 flipY=false 会让身体材质采到错误的青色发光块。
    tex.flipY = true;
    tex.wrapS = THREE.RepeatWrapping; tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(8, state.renderer.capabilities.getMaxAnisotropy());
    try { tex.generateMipmaps = true; tex.minFilter = THREE.LinearMipmapLinearFilter; tex.magFilter = THREE.LinearFilter; } catch (e) {}
    group.emissiveTexture = tex;
    group.emissiveLoaded = true;
    applyEntryToThree(entry);
  } catch (e) {
    console.warn('emissive map load failed', b.url, e);
  } finally {
    group.emissiveLoading = false;
  }
}

function getMaterialForLayer(layer) {
  const entry = state.meshMaterials[Number(layer.materialIndex)];
  if (!entry) return null;
  const group = state.materialsByKey.get(entry.key);
  if (!group) return null;
  if (state.cel.enabled) {
    // 只有用户主动开启电镀时才切换 PBR 表面；自动按 MDF 检测出的反射
    // 不能覆盖卡通材质的 Toon 表面。
    return (state.electroplateEnabled && state.electroplateExplicit) ? group.std : group.toon;
  }
  return group.std;
}

function refreshLayerVisual(layer) {
  if (!layer || !layer._mesh) return;
  const mat = getMaterialForLayer(layer);
  if (mat) layer._mesh.material = mat;
  layer._mesh.visible = layer.visible !== false;
  if (layer._outline) {
    layer._outline.visible = !!(state.cel.enabled && layer.visible !== false && layer.outline !== false && state.cel.thickness > 0);
  }
}

function refreshAllLayers() {
  for (const layer of state.layers) refreshLayerVisual(layer);
}

// ------------------------------------------------------------- camera -------
function fitCamera() {
  const { camera, controls } = state;
  if (!camera || !controls || !state.bounds) return;
  const c = state.bounds.center || [0, 0, 0];
  const s = state.bounds.size || [1, 1, 1];
  const maxDim = Math.max(s[0], s[1], s[2], 0.1);
  const center = new THREE.Vector3(c[0], c[1], c[2]);
  controls.target.copy(center);
  camera.position.set(center.x + maxDim * 0.85, center.y + maxDim * 0.55, center.z + maxDim * 1.45);
  camera.near = Math.max(maxDim / 1000, 0.0005);
  camera.far = Math.max(maxDim * 120, 100);
  camera.updateProjectionMatrix();
  controls.minDistance = maxDim * 0.18;
  controls.maxDistance = maxDim * 14;
  controls.update();
}

// --------------------------------------------------------- load project -----
function disposeProjectScene() {
  if (state.rootGroup) {
    state.rootGroup.traverse((o) => {
      if (o.isMesh && o.geometry) o.geometry.dispose();
    });
    state.scene.remove(state.rootGroup);
    state.rootGroup = null;
  }
  if (state.gridHelper) {
    state.scene.remove(state.gridHelper);
    state.gridHelper.geometry?.dispose();
    state.gridHelper.material?.dispose();
    state.gridHelper = null;
  }
  for (const group of state.materialsByKey.values()) {
    group.std.dispose();
    group.toon.dispose();
  }
  state.materialsByKey.clear();
}

let viewportInfoTimer = null;
function showViewportInfo(text, ms) {
  const el = $('viewportInfo');
  if (!el) return;
  el.textContent = text || '';
  el.classList.add('show');
  if (viewportInfoTimer) clearTimeout(viewportInfoTimer);
  viewportInfoTimer = setTimeout(() => el.classList.remove('show'), ms || 6000);
}

function materialSideForEntry(entry) {
  let f = Number(entry && entry.flags) || 0;
  if (!f && entry && entry.flagsHex) f = parseInt(entry.flagsHex, 16) || 0;
  // BaseTwoSideEnable(0x1) / ForcedTwoSideEnable(0x100) / TwoSideEnable(0x200)
  return (f & 0x301) ? THREE.DoubleSide : THREE.FrontSide;
}

function materialAlphaTestForEntry(entry) {
  let f = Number(entry && entry.flags) || 0;
  if (!f && entry && entry.flagsHex) f = parseInt(entry.flagsHex, 16) || 0;
  // 只有“基础 alpha 测试开启且没有单独 AlphaMask”时才用 Base 贴图 alpha。
  // 有 AlphaMaskUsed 的材质（如帝皇驹 0x289a）alpha 来自 NullMSK/AlphaMap，Base alpha 不能当透明度，否则模型会被整片裁掉。
  if ((f & 0x82) === 0x2) return 0.5;
  if (f & 0x6000000) return 0.5;
  return 0;
}

function loadProject(data) {
  disposeProjectScene();
  const isPreview = !!data.__preview;
  state.sid = isPreview ? null : data.sid;
  state.previewPendingSid = isPreview;
  state.meta = data.meta || {};
  state.bounds = data.bounds;
  state.warnings = data.warnings || [];
  state.meshMaterialNames = data.meshMaterialNames || [];
  state.textures = data.textures || [];
  state.mdfMaterials = data.mdfMaterials || [];
  state.selectedLayerId = (data.layers && data.layers.length) ? data.layers[0].id : null;
  state.electroplateEnabled = false;
  state.electroplateExplicit = false;
  state.skeletons = data.skeletons || [];
  state.skeleton = '';
  state.builtinCel = !!data.builtinCel;
  state.celReasons = data.celReasons || [];
  state.cel.enabled = !!state.builtinCel;

  // Merge mesh-material entries that point to the same MDF material.
  const byMdf = new Map();
  const deduped = (data.meshMaterials || []).map((entry, idx) => {
    if (entry && typeof entry.textureUrl === 'string' && entry.textureUrl.startsWith('/api/')) {
      entry.textureUrl = apiUrl(entry.textureUrl);
    }
    if (entry && typeof entry.normalTextureUrl === 'string' && entry.normalTextureUrl.startsWith('/api/')) {
      entry.normalTextureUrl = apiUrl(entry.normalTextureUrl);
    }
    if (entry && Array.isArray(entry.textureBindings)) {
      for (const b of entry.textureBindings) {
        if (b && typeof b.url === 'string' && b.url.startsWith('/api/')) b.url = apiUrl(b.url);
      }
    }
    if (entry.mdfIndex !== null && entry.mdfIndex !== undefined) {
      if (byMdf.has(entry.mdfIndex)) return byMdf.get(entry.mdfIndex);
      entry.key = 'mdf:' + entry.mdfIndex;
      byMdf.set(entry.mdfIndex, entry);
      return entry;
    }
    entry.key = 'mesh:' + idx;
    return entry;
  });
  const seen = new Set();
  const unique = deduped.filter(e => {
    if (!e || seen.has(e.key)) return false;
    seen.add(e.key);
    return true;
  });
  state.meshMaterials = deduped;

  // MDF 自带金属/反射参数时直接按原值预览，不要因为“电镀”预览开关默认关闭
  // 就强制成 metalness=0.12、roughness=0.6，导致有反射层的 mod 看起来暗淡无光。
  state.electroplateEnabled = !state.cel.enabled && deduped.some((entry) => {
    if (!entry) return false;
    const metal = propValue(entry, 'Metallic_Param', 0);
    const film = propValue(entry, 'Film_Blend', 0);
    return metal >= 0.5 || film >= 0.5;
  });

  updateGradient();
  for (const entry of unique) {
    if (!entry._defaultProps) entry._defaultProps = JSON.parse(JSON.stringify(entry.properties || {}));
    if (entry._defaultFlags === undefined) entry._defaultFlags = entry.flagsHex || '0x0';
    if (entry._defaultBaseMapEnabled === undefined) entry._defaultBaseMapEnabled = true;
    if (entry._defaultBaseMapBrightness === undefined) entry._defaultBaseMapBrightness = 1;
    if (entry._defaultReflectionEnabled === undefined) entry._defaultReflectionEnabled = true;
    if (entry._defaultReflectionStrength === undefined) entry._defaultReflectionStrength = 1;
    // 用 Lambert 而不是 Physical：WebView 的 GL 驱动对重型 PBR 着色器兼容性差，
    // 之前手机 App 内导入成功但画布空白就是 PBR 着色器编译失败。
    const std = new THREE.MeshStandardMaterial({
      color: new THREE.Color(entry.previewColor || '#8d99a8'),
      metalness: 0.5,
      roughness: 0.5,
      envMap: state.envCube,
      envMapIntensity: 1.6,
      side: materialSideForEntry(entry),
      transparent: false,
      alphaTest: 0,
      depthWrite: true,
    });
    const toon = new THREE.MeshToonMaterial({
      color: new THREE.Color(entry.previewColor || '#8d99a8'),
      gradientMap: state.gradientTexture,
      side: materialSideForEntry(entry),
      transparent: false,
      alphaTest: 0,
      depthWrite: true,
    });
    const group = { entry, std, toon, textureLoaded: false, textureLoading: false };
    state.materialsByKey.set(entry.key, group);
    applyEntryToThree(entry);
  }
  // Load textures after groups exist.
  for (const entry of unique) loadEntryTexture(entry);

  state.layers = (data.layers || []).map((l) => ({
    ...l,
    defaultMaterialIndex: Number(l.materialIndex),
    defaultVisible: l.visible !== false,
    defaultOutline: l.outline !== false,
    visible: l.visible !== false,
    outline: l.outline !== false,
  }));

  state.rootGroup = new THREE.Group();
  state.scene.add(state.rootGroup);
  for (const layer of state.layers) {
    const lm = state.meshMaterials[Number(layer.materialIndex)];
    const lname = (lm && lm.name) || layer.materialName || '';
    // 只隐藏很小的独立标准素体（约 777 顶点）；大尺寸的 Body 可能是 mod 正常身体/手臂，不能误隐藏。
    if (layer.baseBody || (lm && (lm.mdfIndex === null || lm.mdfIndex === undefined) && /^body$/i.test(lname))) {
      layer.baseBody = true;
      if (Number(layer.vertexCount || 0) <= 1000) layer.visible = false;
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(layer.positions || [], 3));
    if (layer.normals && layer.normals.length) geom.setAttribute('normal', new THREE.Float32BufferAttribute(layer.normals, 3));
    if (layer.uvs && layer.uvs.length) geom.setAttribute('uv', new THREE.Float32BufferAttribute(layer.uvs, 2));
    geom.setIndex(layer.indices || []);
    if (!geom.attributes.normal) geom.computeVertexNormals();

    const mesh = new THREE.Mesh(geom, getMaterialForLayer(layer) || new THREE.MeshStandardMaterial());
    mesh.frustumCulled = false;
    state.rootGroup.add(mesh);
    const outline = new THREE.Mesh(geom, state.outlineMaterial);
    outline.frustumCulled = false;
    state.rootGroup.add(outline);
    layer._mesh = mesh;
    layer._outline = outline;
    refreshLayerVisual(layer);
  }

  // Ground grid for orientation.
  const b = state.bounds;
  if (b) {
    const size = Math.max(b.size[0], b.size[1], b.size[2], 0.2) * 1.5;
    const grid = new THREE.GridHelper(size, 20, 0x3e5873, 0x223044);
    grid.position.set(b.center[0], b.min[1] - Math.max(b.size[1], 0.1) * 0.02, b.center[2]);
    grid.material.transparent = true;
    grid.material.opacity = 0.38;
    state.scene.add(grid);
    state.gridHelper = grid;
  }

  $('emptyState').classList.add('hidden');
  let vinfo = `${state.meta.meshName || 'model'} · ${state.layers.length} 层 · ${state.meta.mdfName || 'mdf'}`;
  if (state.warnings.length) {
    vinfo += ' · 提示:' + state.warnings[0].replace(/\s+/g, ' ').slice(0, 80);
  }
  showViewportInfo(vinfo);
  fitCamera();
  syncCelUI();
  renderLayerList();
  updateMaterialPanel();
  renderCelEditor();
  setMobileTab('layers');
  if (state.sid && !state.skeleton) {
    const own = state.skeletons.filter(sk => !sk.builtin);
    const autoId = own.length === 1 ? own[0].id : '';
    if (autoId) {
      setTimeout(() => {
        if (state.sid && !state.skeleton) applySkeleton(autoId);
      }, 0);
    }
  }
}

// ------------------------------------------------------------- UI: layers ---
function selectedLayer() {
  return state.layers.find(l => l.id === state.selectedLayerId) || state.layers[0] || null;
}

function materialNameForLayer(layer) {
  const entry = state.meshMaterials[Number(layer.materialIndex)];
  return entry ? entry.name : (layer.materialName || '未知材质');
}

function renderLayerList() {
  const host = $('layerList');
  host.innerHTML = '';
  $('layerCount').textContent = state.layers.length ? `${state.layers.length} 层` : '';
  if (!state.layers.length) {
    host.innerHTML = '<div class="empty-panel">导入模型后在这里显示材质层</div>';
    return;
  }
  if (state.layers.some(l => l.baseBody)) {
    const tip = document.createElement('div');
    tip.className = 'hint';
    tip.textContent = '检测到 mod 自带素体（Body）层，已默认隐藏；勾选该层即可显示。';
    host.appendChild(tip);
  }
  state.layers.forEach((layer, idx) => {
    const row = document.createElement('div');
    row.className = 'layer-row' + (layer.id === state.selectedLayerId ? ' selected' : '');
    row.dataset.layerId = String(layer.id);

    const top = document.createElement('div');
    top.className = 'layer-top';
    const vis = document.createElement('input');
    vis.type = 'checkbox';
    vis.checked = layer.visible !== false;
    vis.title = '显示/隐藏此层';
    vis.addEventListener('click', e => e.stopPropagation());
    vis.addEventListener('change', () => {
      layer.visible = vis.checked;
      refreshLayerVisual(layer);
    });
    const title = document.createElement('div');
    title.className = 'layer-title';
    title.textContent = `层 ${idx + 1} · ${materialNameForLayer(layer)}` + (layer.baseBody ? '（素体，默认隐藏）' : '');
    const controls = document.createElement('div');
    controls.className = 'layer-controls';
    const up = document.createElement('button');
    up.className = 'mini-btn'; up.textContent = '↑'; up.title = '上移（影响导出顺序）'; up.disabled = idx === 0;
    up.addEventListener('click', e => { e.stopPropagation(); if (idx > 0) { const t = state.layers[idx - 1]; state.layers[idx - 1] = state.layers[idx]; state.layers[idx] = t; renderLayerList(); } });
    const down = document.createElement('button');
    down.className = 'mini-btn'; down.textContent = '↓'; down.title = '下移（影响导出顺序）'; down.disabled = idx === state.layers.length - 1;
    down.addEventListener('click', e => { e.stopPropagation(); if (idx < state.layers.length - 1) { const t = state.layers[idx + 1]; state.layers[idx + 1] = state.layers[idx]; state.layers[idx] = t; renderLayerList(); } });
    controls.append(up, down);
    top.append(vis, title, controls);

    const meta = document.createElement('div');
    meta.className = 'layer-meta';
    const m1 = document.createElement('span');
    m1.textContent = `${layer.vertexCount} 顶点 / ${layer.faceCount} 面`;
    const outlineWrap = document.createElement('label');
    outlineWrap.title = '此层是否生成/显示描边外壳';
    const outlineCb = document.createElement('input');
    outlineCb.type = 'checkbox';
    outlineCb.checked = layer.outline !== false;
    outlineCb.addEventListener('click', e => e.stopPropagation());
    outlineCb.addEventListener('change', () => {
      layer.outline = outlineCb.checked;
      refreshLayerVisual(layer);
    });
    outlineWrap.append(outlineCb, document.createTextNode('描边'));
    meta.append(m1, outlineWrap);

    row.append(top, meta);
    row.addEventListener('click', () => {
      state.selectedLayerId = layer.id;
      renderLayerList();
      updateMaterialPanel();
      if (document.body.dataset.tab === 'electroplate') renderElectroplateTab();
    });
    host.append(row);
  });
}

// ----------------------------------------------------------- UI: material ---
function uniqueMaterialEntries() {
  const seen = new Set();
  const out = [];
  for (const e of state.meshMaterials) {
    if (!e || e.mdfIndex === null || e.mdfIndex === undefined) continue;
    if (!e.key) e.key = 'mdf:' + e.mdfIndex;
    if (seen.has(e.key)) continue;
    seen.add(e.key);
    out.push(e);
  }
  return out;
}

const ELECTROPLATE_KEYS = ['S_col_R', 'S_col_G', 'Emissive_color', 'Metallic_Param', 'Blend_roughness', 'Film_Blend', 'Film_Thickness', 'Film_IOR', 'UseNRRT', 'Emissive_intensity', 'Emissive_speed', 'Rim_Emissive_intensity', 'Rim_Emissive_Blend', 'Translucency_Param', 'Blend_rate', 'S_col_R_Emissive_intensity', 'S_col_G_Emissive_intensity'];

const MATERIAL_KEY_ORDER = [
  'S_col_R', 'S_col_G', 'Emissive_color', 'Metallic_Param', 'Blend_roughness',
  'Film_Blend', 'Film_Thickness', 'Film_IOR', 'UseNRRT', 'Emissive_intensity',
  'Emissive_speed', 'Rim_Emissive_intensity', 'Rim_Emissive_Blend',
  'Translucency_Param', 'Blend_rate', 'Dissolve', 'Nuki',
];

const MATERIAL_PROP_LABELS = {
  S_col_R: '基色 R',
  S_col_G: '光泽色 G',
  Emissive_color: '自发光颜色',
  Metallic_Param: '金属度',
  BackFaceNormalFilp: '背面法线翻转',
  Blend_rate: '混合率',
  Blend_roughness: '粗糙度',
  Translucency_Param: '透光强度',
  NoMap_Translucency_Param: '无贴图透光',
  uv1or2_AlphaMap: 'Alpha 贴图 UV 通道',
  Nuki: '镂空阈值',
  UseNuki_Dissolve: '启用镂空溶解',
  Nuki_Dissolve: '镂空溶解',
  Dissolve: '溶解',
  S_col_R_Emissive_intensity: '基色 R 自发光',
  S_col_G_Emissive_intensity: '光泽色 G 自发光',
  Film_Thickness: '清漆厚度',
  Film_IOR: '清漆折射率',
  Film_Blend: '清漆混合',
  Emissive_intensity: '自发光强度',
  Emissive_speed: '自发光速度',
  Fur_Tile: '毛发平铺',
  Fur_ColorBlend: '毛发颜色混合',
  Fur_velocity_intensity: '毛发速度强度',
  Fur_edge_Blend: '毛发边缘混合',
  UseNRRT: '启用 NRRT（电镀/反射）',
  Rim_Emissive_intensity: '边缘自发光强度',
  Rim_Emissive_Blur: '边缘自发光模糊',
  Rim_Emissive_Blend: '边缘自发光混合',
};

function propLabelHtml(name) {
  const zh = MATERIAL_PROP_LABELS[name] || name;
  return esc(zh) + ' <span class="code">' + esc(name) + '</span>';
}

// 参数直接取自游戏目录里正常工作的两个牙狼 mod：
// 亮金 = 牙狼-狂野399-黄金质感-描边（flags 0x2b9b）
// 深金 = 牙狼-黑带280-深金（flags 0x2b9b）
const ELECTROPLATE_PRESET = {
  Metallic_Param: [1],
  Blend_roughness: [0.15],
  Film_Blend: [1],
  Film_Thickness: [1],
  Film_IOR: [0.9],
  UseNRRT: [0],
  Emissive_speed: [0],
  S_col_R_Emissive_intensity: [0],
  S_col_G_Emissive_intensity: [0],
  Translucency_Param: [0.5],
  Blend_rate: [0],
  Dissolve: [1],
  Nuki: [0.5],
};
const ELECTROPLATE_FLAGS = '0x2b9b';

function materialPropRange(name, val) {
  const n = Number(val) || 0;
  if (/col|color/i.test(name)) return { min: 0, max: 1, step: 0.005 };
  if (name === 'Film_Thickness') return { min: 0, max: 5, step: 0.01 };
  if (name === 'Film_IOR') return { min: 0, max: 3, step: 0.01 };
  if (name === 'Fur_Tile') return { min: 0, max: 50, step: 0.1 };
  if (name === 'Rim_Emissive_Blur') return { min: 0, max: 10, step: 0.01 };
  if (/Emissive/i.test(name)) return { min: 0, max: 5, step: 0.01 };
  if (['Metallic_Param', 'Blend_roughness', 'Film_Blend', 'UseNRRT', 'BackFaceNormalFilp',
       'Nuki', 'Translucency_Param', 'Blend_rate', 'Dissolve'].includes(name)) {
    return { min: 0, max: 1, step: 0.01 };
  }
  return { min: Math.min(-1, n < 0 ? n * 2 : 0), max: Math.max(1, Math.abs(n) * 4), step: 0.01 };
}

function propSlidersHtml(entry, names) {
  let html = '';
  for (const pname of names) {
    if (!entry.properties || !Object.prototype.hasOwnProperty.call(entry.properties, pname)) continue;
    let vals = entry.properties[pname];
    if (!Array.isArray(vals)) vals = [Number(vals) || 0];
    for (let ci = 0; ci < vals.length; ci++) {
      const raw = Number(vals[ci]) || 0;
      const rng = materialPropRange(pname, raw);
      const comps = vals.length;
      const suffix = comps > 1 ? ' <span class="code">[' + (['R', 'G', 'B', 'A'][ci] || ci) + ']</span>' : '';
      const resetBtn = ci === 0 ? ' <button type="button" class="mini-btn prop-reset" data-prop="' + esc(pname) + '" style="font-size:10px;padding:2px 5px;">恢复默认</button>' : '';
      html += '<div class="field prop-field"><div class="field-head"><label>' + propLabelHtml(pname) + suffix +
        '</label><span class="val">' + raw.toFixed(3) + '</span>' + resetBtn + '</div>' +
        '<input type="range" data-prop="' + esc(pname) + '" data-comp="' + ci + '" min="' + rng.min +
        '" max="' + rng.max + '" step="' + rng.step + '" value="' + raw + '"></div>';
    }
  }
  return html;
}

function applyPresetToEntry(e, preset, flagsHex) {
  if (!e) return;
  if (!e.properties) e.properties = {};
  for (const k of Object.keys(preset)) {
    if (!Object.prototype.hasOwnProperty.call(e.properties, k)) continue;
    const cur = e.properties[k];
    const want = preset[k];
    if (Array.isArray(cur) && Array.isArray(want)) {
      e.properties[k] = cur.map((v, i) => want[i] !== undefined ? want[i] : (Number(v) || 0));
    } else if (Array.isArray(want)) {
      e.properties[k] = want.slice();
    } else {
      e.properties[k] = want;
    }
  }
  if (flagsHex) e.flagsHex = flagsHex;
  applyEntryToThree(e);
}

function applyPresetToAllMaterials(preset, flagsHex) {
  for (const e of uniqueMaterialEntries()) applyPresetToEntry(e, preset, flagsHex);
}

function applyElectroplateToAll() {
  // 只改电镀相关材质参数，不覆盖 mod 自带的贴图/颜色/自发光；
  // 亮金与深金的区别来自贴图本身。
  for (const e of uniqueMaterialEntries()) applyPresetToEntry(e, ELECTROPLATE_PRESET, ELECTROPLATE_FLAGS);
}

function copyMaterialSettingsToAll(entry) {
  const preset = {};
  for (const [k, v] of Object.entries(entry.properties || {})) preset[k] = Array.isArray(v) ? v.slice() : [v];
  for (const e of uniqueMaterialEntries()) {
    applyPresetToEntry(e, preset, entry.flagsHex);
    e.baseMapEnabled = entry.baseMapEnabled !== false;
    e.baseMapBrightness = Number(entry.baseMapBrightness ?? 1);
    e.reflectionEnabled = entry.reflectionEnabled !== false;
    e.reflectionStrength = Number(entry.reflectionStrength ?? 1);
    applyEntryToThree(e);
  }
}

async function uploadSkeletonFile(file) {
  if (!state.sid) { toast('请先导入模型，再加载骨骼文件', 'error'); return; }
  setBusy(true);
  try {
    const buf = await file.arrayBuffer();
    const res = await fetch(apiUrl('/api/load_skeleton') + '?sid=' + encodeURIComponent(state.sid) + '&name=' + encodeURIComponent(file.name), {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: buf,
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || ('HTTP ' + res.status));
    state.skeletons = data.skeletons || [];
    const own = state.skeletons.filter(sk => !sk.builtin);
    if (own.length && !state.skeleton) {
      await applySkeleton(own[own.length - 1].id);
    } else {
      renderSkeletonTab();
    }
    toast('已加载骨骼文件：' + file.name, 'good');
  } catch (e) {
    toast('骨骼文件加载失败：' + (e.message || e), 'error');
  } finally {
    setBusy(false);
  }
}

async function applySkeleton(sid) {
  if (!state.sid) { toast('当前是示例/预览会话，请先导入模型', 'error'); return; }
  setBusy(true);
  try {
    const res = await fetch(apiUrl('/api/skeleton'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sid: state.sid, skeleton: sid || null }),
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || ('HTTP ' + res.status));
    for (const upd of data.layers || []) {
      const layer = state.layers.find(l => l.id === upd.id);
      if (!layer) continue;
      layer.positions = upd.positions;
      if (layer._mesh) {
        const geom = layer._mesh.geometry;
        const attr = geom.attributes.position;
        if (attr && attr.array && attr.array.length === upd.positions.length) {
          attr.array.set(upd.positions);
          attr.needsUpdate = true;
          geom.computeBoundingSphere();
        }
      }
    }
    if (data.bounds) state.bounds = data.bounds;
    state.skeleton = sid || '';
    fitCamera();
    renderSkeletonTab();
    const nm = sid ? ((state.skeletons.find(s => s.id === sid) || {}).name || sid) : '原始骨骼';
    if (data.warning) toast(data.warning, 'error');
    else toast('已应用骨骼：' + nm, 'good');
  } catch (e) {
    toast('骨骼应用失败：' + (e.message || e), 'error');
  } finally {
    setBusy(false);
  }
}

function renderSkeletonTab() {
  const host = $('skeletonEditor');
  if (!host) return;
  const skels = state.skeletons || [];
  host.innerHTML = `
    <div class="mat-title">骨骼选择</div>
    <div class="mat-sub">${skels.length ? ('检测到 ' + skels.length + ' 个骨骼 JSON') : '当前 mod 未提供骨骼 JSON'}</div>
    <div class="field">
      <div class="field-head"><label>预览骨骼</label></div>
      <select id="skeletonSelect" ${skels.length ? '' : 'disabled'}>
        <option value="" ${state.skeleton ? '' : 'selected'}>原始骨骼（不应用偏移）</option>
        ${skels.map(s => `<option value="${esc(s.id)}" ${state.skeleton === s.id ? 'selected' : ''}>${esc(s.name)}（${s.count || 0} 骨）</option>`).join('')}
      </select>
    </div>
    <div class="field">
      <div class="field-head"><label>导入骨骼 mod（zip / json）</label></div>
      <input type="file" id="skeletonFileInput" accept=".zip,.json,application/zip,application/json">
    </div>
    <div class="hint">应用骨骼 JSON 后，预览顶点会按权重跟随骨骼偏移，用于修正女号/改骨骼 mod 的比例；只影响预览，不修改导出的 mesh 数据。</div>
    <div class="hint">Mod 自带骨骼会自动列在上方；也可以导入其他骨骼 mod 的 zip/json（例如塔菲修复.zip）。</div>
    ${skels.length ? '<div class="hint">切换骨骼会立即重新计算模型预览。</div>' : '<div class="hint">当前 mod 没有自带骨骼，请导入骨骼 mod 的 zip/json。</div>'}
  `;
  const sel = $('skeletonSelect');
  if (sel) sel.addEventListener('change', () => applySkeleton(sel.value));
  const fileInp = $('skeletonFileInput');
  if (fileInp) fileInp.addEventListener('change', () => {
    const f = fileInp.files && fileInp.files[0];
    if (f) uploadSkeletonFile(f);
  });
}

function setElectroplatePreview(on) {
  state.electroplateEnabled = !!on;
  state.electroplateExplicit = true;
  for (const e of uniqueMaterialEntries()) applyEntryToThree(e);
  refreshAllLayers();
}

function renderElectroplateTab() {
  const host = $('electroplateEditor');
  if (!host) return;
  const layer = selectedLayer();
  const nameEl = $('selElectroName');
  if (!layer) {
    host.innerHTML = '<div class="empty-panel">选择一个材质层查看电镀属性</div>';
    if (nameEl) nameEl.textContent = '';
    return;
  }
  const entry = state.meshMaterials[Number(layer.materialIndex)];
  if (!entry) {
    host.innerHTML = '<div class="empty-panel">当前层没有可识别的材质。</div>';
    if (nameEl) nameEl.textContent = '';
    return;
  }
  if (nameEl) nameEl.textContent = entry.name || '';
  const allNames = Object.keys(entry.properties || {});
  const epNames = ELECTROPLATE_KEYS.filter(n => allNames.includes(n));
  const sliders = propSlidersHtml(entry, epNames);
  const syncChecked = state.syncAllMaterials ? 'checked' : '';
  host.innerHTML = `
    <div class="mat-title">${esc(entry.name || '未命名材质')}</div>
    <div class="mat-sub">${entry.mdfIndex !== null && entry.mdfIndex !== undefined ? `MDF 材质 #${entry.mdfIndex}` : 'MDF 中找不到对应材质'}</div>
    <div class="field" style="margin:8px 0;">
      <div class="field-head"><label class="check-line"><input type="checkbox" id="electroplatePreview" ${state.electroplateEnabled ? 'checked' : ''}> 启用伽电镀效果（实时预览）</label>
        <button type="button" class="mini-btn" id="resetElectroPreview" style="font-size:10px;padding:2px 5px;">恢复默认</button>
      </div>
    </div>
    <div class="batch-row" style="display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 10px;">
      <button class="btn primary" id="applyElectroplate" style="flex:1 1 100%;">一键电镀（全部部件）</button>
      <button class="btn" id="applyAllParts" style="flex:1 1 45%;">复制当前到全部</button>
      <label class="check-line" style="flex:1 1 45%;display:flex;align-items:center;gap:6px;">
        <input type="checkbox" id="syncAllMatsElec" ${syncChecked}> 同步全部部件
      </label>
    </div>
    <div class="field">
      <div class="field-head"><label>反射层（NRMR / 环境反射）</label>
        <label class="check-line" style="display:flex;align-items:center;gap:6px;"><input type="checkbox" id="epReflectionToggle" ${entry.reflectionEnabled !== false ? 'checked' : ''}> 启用</label>
        <button type="button" class="mini-btn" id="resetEpReflection" style="font-size:10px;padding:2px 5px;">恢复默认</button>
      </div>
      <div class="field-head"><label>反射强度</label><span class="val" id="epReflectionStrengthVal">${Number(entry.reflectionStrength ?? 1).toFixed(2)}</span></div>
      <input type="range" id="epReflectionStrength" min="0" max="3" step="0.05" value="${Number(entry.reflectionStrength ?? 1)}">
      <div class="hint">${entry.normalTextureUrl ? '已找到 NRMR 反射/法线层贴图。' : '这个 mod 材质只提供基础颜色贴图，没有 NRMR/法线贴图；反射层只能调节环境反射。'}</div>
    </div>
    ${sliders || '<div class="hint">这个材质没有电镀相关属性。</div>'}
    <div class="hint">拖动即时生效；勾选“同步全部部件”后改任意一项会同步到所有材质。未启用「电镀效果」时，预览按基础贴图显示。开启卡通渲染时会保留黑色描边并叠加电镀 PBR 材质。</div>
  `;
  // events
  $('electroplatePreview').addEventListener('change', (e) => { setElectroplatePreview(e.target.checked); });
  $('resetElectroPreview').addEventListener('click', () => { setElectroplatePreview(false); renderElectroplateTab(); });
  $('applyElectroplate').addEventListener('click', () => {
    applyElectroplateToAll();
    setElectroplatePreview(true);
    renderElectroplateTab();
    toast('已对全部部件应用电镀参数', 'good');
  });
  $('applyAllParts').addEventListener('click', () => {
    copyMaterialSettingsToAll(entry);
    setElectroplatePreview(true);
    renderElectroplateTab();
    toast('已把当前材质（含电镀/贴图/反射设置）复制到全部部件', 'good');
  });
  $('syncAllMatsElec').addEventListener('change', (e) => {
    state.syncAllMaterials = e.target.checked;
    toast(state.syncAllMaterials ? '已开启：所有选项同步到全部部件' : '已关闭全部部件同步', 'good');
  });
  const ensureElectroPreview = () => {
    if (!state.electroplateEnabled) {
      state.electroplateEnabled = true;
      const cb = $('electroplatePreview'); if (cb) cb.checked = true;
      return true;
    }
    return false;
  };
  $('epReflectionToggle').addEventListener('change', (e) => {
    const wasOff = ensureElectroPreview();
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const t of targets) { t.reflectionEnabled = e.target.checked; applyEntryToThree(t); }
    if (wasOff) for (const t of uniqueMaterialEntries()) applyEntryToThree(t);
  });
  $('epReflectionStrength').addEventListener('input', (e) => {
    const val = Number(e.target.value);
    const wasOff = ensureElectroPreview();
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const t of targets) { t.reflectionStrength = val; applyEntryToThree(t); }
    if (wasOff) for (const t of uniqueMaterialEntries()) applyEntryToThree(t);
    const v = $('epReflectionStrengthVal'); if (v) v.textContent = val.toFixed(2);
  });
  $('resetEpReflection').addEventListener('click', () => {
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const t of targets) {
      t.reflectionEnabled = t._defaultReflectionEnabled !== false;
      t.reflectionStrength = Number(t._defaultReflectionStrength ?? 1);
      applyEntryToThree(t);
    }
    renderElectroplateTab();
  });
  host.querySelectorAll('input[type=range][data-prop]').forEach((inp) => {
    inp.addEventListener('input', () => {
      const prop = inp.dataset.prop;
      const comp = Number(inp.dataset.comp) || 0;
      const value = Number(inp.value);
      const wasOff = ensureElectroPreview();
      const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
      for (const e of targets) {
        if (!e.properties || !Object.prototype.hasOwnProperty.call(e.properties, prop)) continue;
        let arr = e.properties[prop];
        if (!Array.isArray(arr)) arr = [Number(arr) || 0];
        arr = arr.slice();
        while (arr.length <= comp) arr.push(0);
        arr[comp] = value;
        e.properties[prop] = arr;
        applyEntryToThree(e);
      }
      if (wasOff) for (const e of uniqueMaterialEntries()) applyEntryToThree(e);
      const valEl = inp.closest('.field') && inp.closest('.field').querySelector('.val');
      if (valEl) valEl.textContent = value.toFixed(3);
    });
  });
  host.querySelectorAll('.prop-reset').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const p = btn.dataset.prop;
      const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
      for (const t of targets) {
        if (!t._defaultProps || !Object.prototype.hasOwnProperty.call(t._defaultProps, p)) continue;
        if (!t.properties) t.properties = {};
        const def = t._defaultProps[p];
        t.properties[p] = Array.isArray(def) ? def.slice() : def;
        applyEntryToThree(t);
      }
      renderElectroplateTab();
    });
  });
}

function updateMaterialPanel() {
  const host = $('materialEditor');
  const layer = selectedLayer();
  if (!layer) {
    host.innerHTML = '<div class="empty-panel">选择一个材质层查看属性</div>';
    $('selMatName').textContent = '';
    return;
  }
  const entry = state.meshMaterials[Number(layer.materialIndex)];
  if (!entry) {
    host.innerHTML = '<div class="empty-panel">当前层没有可识别的材质。</div>';
    $('selMatName').textContent = '';
    return;
  }
  $('selMatName').textContent = entry.name || '';
  const options = state.meshMaterialNames.map((name, i) =>
    `<option value="${i}" ${i === Number(layer.materialIndex) ? 'selected' : ''}>${i}: ${esc(name)}</option>`).join('');
  const textureHtml = entry.textureUrl
    ? `<div class="mat-swatch"><img src="${esc(entry.textureUrl)}" alt="texture"></div>`
    : `<div class="mat-swatch" style="background:${esc(entry.previewColor || '#8d99a8')}"></div>`;
  const texName = entry.textureUrl ? (entry.textureName || entry.baseTextureStem || '贴图') : '无贴图（占位色，仅预览）';
  const texPath = entry.baseTexturePath || '';

  const allNames = Object.keys(entry.properties || {});
  const keyNames = MATERIAL_KEY_ORDER.filter(n => !ELECTROPLATE_KEYS.includes(n) && allNames.includes(n));
  const otherNames = allNames.filter(n => !ELECTROPLATE_KEYS.includes(n) && !keyNames.includes(n)).sort();
  const keyHtml = propSlidersHtml(entry, keyNames);
  const otherHtml = propSlidersHtml(entry, otherNames);
  const syncChecked = state.syncAllMaterials ? 'checked' : '';
  const bindings = Array.isArray(entry.textureBindings) ? entry.textureBindings : [];
  const bindHtml = bindings.length ? `
    <div class="field">
      <div class="field-head"><label>材质贴图槽（${bindings.length} 张）</label></div>
      <select id="texBindingSelect">
        ${bindings.map((b, i) => `<option value="${i}" ${b.path === entry.baseTexturePath ? 'selected' : ''} ${b.url ? '' : 'disabled'}>${esc(b.type || ('槽 ' + i))}${b.url ? '' : '（未匹配）'} · ${esc(String(b.path || '').split('/').pop())}</option>`).join('')}
      </select>
      <button class="btn" id="useTexBinding" style="margin-top:6px;width:100%;">用所选贴图作为基础贴图</button>
      <div class="hint">这个 mod 共绑定 ${bindings.length} 张贴图；可切换任意已匹配贴图作为颜色层。</div>
    </div>` : '';

  host.innerHTML = `
    <div class="mat-title">${esc(entry.name || '未命名材质')}</div>
    <div class="mat-sub">${entry.mdfIndex !== null && entry.mdfIndex !== undefined ? `MDF 材质 #${entry.mdfIndex}` : 'MDF 中找不到对应材质（仅几何预览）'}</div>
    <div class="batch-row" style="display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 10px;">
      <button class="btn primary" id="applyAllParts" style="flex:1 1 48%;">复制当前到全部</button>
      <button class="btn" id="batchAllParts" style="flex:1 1 48%;">全部（批量调整）</button>
      <label class="check-line" style="flex:1 1 100%;display:flex;align-items:center;gap:6px;">
        <input type="checkbox" id="syncAllMats" ${syncChecked}> 同步全部部件（所有选项）
      </label>
    </div>
    <div class="field">
      <div class="field-head"><label>当前层材质层（可改绑）</label><button type="button" class="mini-btn" id="resetAllAssign" style="font-size:10px;padding:2px 5px;">恢复全部绑定</button><button type="button" class="mini-btn" id="resetAssign" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
      <select id="matAssignSelect">${options}</select>
    </div>
    <div class="mat-texture">
      ${textureHtml}
      <div class="mat-texinfo"><b>${esc(texName)}</b><br>${esc(texPath)}</div>
    </div>
    ${bindHtml}
    <div class="mat-layer-editor" style="margin:8px 0 10px;">
      <div class="field">
        <div class="field-head"><label>基础贴图（颜色层）</label>
          <label class="check-line" style="display:flex;align-items:center;gap:6px;"><input type="checkbox" id="baseMapToggle" ${entry.baseMapEnabled !== false ? 'checked' : ''}> 启用</label>
          <button type="button" class="mini-btn" id="resetBaseMap" style="font-size:10px;padding:2px 5px;">恢复默认</button>
        </div>
        <div class="field-head"><label>贴图亮度</label><span class="val" id="baseMapBrightnessVal">${Number(entry.baseMapBrightness ?? 1).toFixed(2)}</span></div>
        <input type="range" id="baseMapBrightness" min="0.2" max="2" step="0.05" value="${Number(entry.baseMapBrightness ?? 1)}">
      </div>
    </div>
    ${entry.mdfIndex === null || entry.mdfIndex === undefined
      ? '<div class="hint warn">MDF 中找不到这个材质名，属性编辑不可用；仍可调整材质层顺序/显示/改绑。</div>'
      : keyHtml + (otherHtml ? `<details class="advanced"><summary>更多属性（${otherNames.length} 项）</summary>${otherHtml}</details>` : '') + `
      <div class="hint">这里只保留非电镀的材质属性。电镀相关参数（金属度、粗糙度、清漆、UseNRRT、颜色/自发光等）已移到最右侧「电镀」标签页。</div>
      <details class="advanced">
        <summary>高级（导出用）</summary>
        <div class="field">
          <div class="field-head"><label>材质 flags（十六进制）</label><button type="button" class="mini-btn" id="resetFlags" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
          <input type="text" id="matFlags" value="${esc(entry.flagsHex || '0x0')}">
        </div>
        <div class="hint">flags 会影响游戏内渲染；预览不会完整模拟所有位。BaseDielectricMap 路径只读。</div>
      </details>`}
  `;

  const assign = $('matAssignSelect');
  assign.addEventListener('change', () => {
    layer.materialIndex = Number(assign.value);
    layer.materialName = materialNameForLayer(layer);
    refreshLayerVisual(layer);
    renderLayerList();
    updateMaterialPanel();
    if (document.body.dataset.tab === 'electroplate') renderElectroplateTab();
  });
  const useTexBinding = $('useTexBinding');
  if (useTexBinding) useTexBinding.addEventListener('click', () => {
    const sel = $('texBindingSelect');
    if (!sel) return;
    const b = bindings[Number(sel.value)];
    if (!b) return;
    if (!b.url) { toast('这张贴图未在 mod 中匹配到', 'error'); return; }
    entry.textureUrl = b.url;
    entry.textureName = b.name || b.path;
    entry.baseTexturePath = b.path;
    entry.baseTextureType = b.type || '';
    const group = state.materialsByKey.get(entry.key);
    if (group) { group.baseTexture = null; group.textureLoaded = false; group.textureLoading = false; }
    loadEntryTexture(entry);
    updateMaterialPanel();
    toast('已把 ' + (b.type || '贴图') + ' 作为基础贴图', 'good');
  });
  const resetAllAssign = $('resetAllAssign');
  if (resetAllAssign) resetAllAssign.addEventListener('click', () => {
    for (const l of state.layers) {
      if (l.defaultMaterialIndex !== undefined) l.materialIndex = l.defaultMaterialIndex;
      l.materialName = materialNameForLayer(l);
      refreshLayerVisual(l);
    }
    renderLayerList();
    updateMaterialPanel();
    if (document.body.dataset.tab === 'electroplate') renderElectroplateTab();
    toast('已恢复全部材质层绑定', 'good');
  });
  const syncCb = $('syncAllMats');
  if (syncCb) syncCb.addEventListener('change', () => {
    state.syncAllMaterials = syncCb.checked;
    toast(state.syncAllMaterials ? '已开启：所有选项同步到全部部件' : '已关闭全部部件同步', 'good');
  });
  const copyAllBtn = $('applyAllParts');
  if (copyAllBtn) copyAllBtn.addEventListener('click', () => {
    copyMaterialSettingsToAll(entry);
    updateMaterialPanel();
    toast('已把当前材质（含电镀/贴图/反射设置）复制到全部部件', 'good');
  });
  const batchAllBtn = $('batchAllParts');
  if (batchAllBtn) batchAllBtn.addEventListener('click', () => {
    state.syncAllMaterials = true;
    const cb = $('syncAllMats'); if (cb) cb.checked = true;
    toast('已开启全部部件批量调整：下面的修改会应用到所有材质', 'good');
  });

  const baseToggle = $('baseMapToggle');
  if (baseToggle) baseToggle.addEventListener('change', () => {
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const e of targets) { e.baseMapEnabled = baseToggle.checked; applyEntryToThree(e); }
  });
  const baseBright = $('baseMapBrightness');
  if (baseBright) baseBright.addEventListener('input', () => {
    const val = Number(baseBright.value);
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const e of targets) { e.baseMapBrightness = val; applyEntryToThree(e); }
    const v = $('baseMapBrightnessVal'); if (v) v.textContent = val.toFixed(2);
  });
  const reflToggle = $('reflectionToggle');
  if (reflToggle) reflToggle.addEventListener('change', () => {
    entry.reflectionEnabled = reflToggle.checked;
    applyEntryToThree(entry);
  });
  const reflStrength = $('reflectionStrength');
  if (reflStrength) reflStrength.addEventListener('input', () => {
    entry.reflectionStrength = Number(reflStrength.value);
    const v = $('reflectionStrengthVal'); if (v) v.textContent = entry.reflectionStrength.toFixed(2);
    applyEntryToThree(entry);
  });
  const resetBase = $('resetBaseMap');
  if (resetBase) resetBase.addEventListener('click', () => {
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const e of targets) {
      e.baseMapEnabled = e._defaultBaseMapEnabled !== false;
      e.baseMapBrightness = Number(e._defaultBaseMapBrightness ?? 1);
      applyEntryToThree(e);
    }
    updateMaterialPanel();
  });
  const resetRefl = $('resetReflection');
  if (resetRefl) resetRefl.addEventListener('click', () => {
    entry.reflectionEnabled = entry._defaultReflectionEnabled !== false;
    entry.reflectionStrength = Number(entry._defaultReflectionStrength ?? 1);
    applyEntryToThree(entry); updateMaterialPanel();
  });
  const resetAssign = $('resetAssign');
  if (resetAssign) resetAssign.addEventListener('click', () => {
    if (layer.defaultMaterialIndex !== undefined) {
      layer.materialIndex = layer.defaultMaterialIndex;
      layer.materialName = materialNameForLayer(layer);
      refreshLayerVisual(layer); renderLayerList(); updateMaterialPanel();
    }
  });
  const resetFlags = $('resetFlags');
  if (resetFlags) resetFlags.addEventListener('click', () => {
    const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
    for (const e of targets) { e.flagsHex = e._defaultFlags || '0x0'; e.flags = parseInt(e.flagsHex, 16) || 0; }
    updateMaterialPanel();
  });
  host.querySelectorAll('.prop-reset').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const p = btn.dataset.prop;
      const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
      for (const t of targets) {
        if (!t._defaultProps || !Object.prototype.hasOwnProperty.call(t._defaultProps, p)) continue;
        if (!t.properties) t.properties = {};
        const def = t._defaultProps[p];
        t.properties[p] = Array.isArray(def) ? def.slice() : def;
        applyEntryToThree(t);
      }
      updateMaterialPanel();
    });
  });

  const applyElec = $('applyElectroplate');
  if (applyElec) applyElec.addEventListener('click', () => {
    applyElectroplateToAll();
    updateMaterialPanel();
    toast('已对全部部件应用电镀参数', 'good');
  });
  const applyAll = $('applyAllParts');
  if (applyAll) applyAll.addEventListener('click', () => {
    const preset = {};
    for (const [k, v] of Object.entries(entry.properties || {})) preset[k] = Array.isArray(v) ? v.slice() : [v];
    applyPresetToAllMaterials(preset, entry.flagsHex);
    updateMaterialPanel();
    toast('已把当前材质复制到全部部件', 'good');
  });

  if (entry.mdfIndex !== null && entry.mdfIndex !== undefined) {
    host.querySelectorAll('input[type=range][data-prop]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const prop = inp.dataset.prop;
        const comp = Number(inp.dataset.comp) || 0;
        const value = Number(inp.value);
        const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
        for (const e of targets) {
          if (!e.properties || !Object.prototype.hasOwnProperty.call(e.properties, prop)) continue;
          let arr = e.properties[prop];
          if (!Array.isArray(arr)) arr = [Number(arr) || 0];
          arr = arr.slice();
          while (arr.length <= comp) arr.push(0);
          arr[comp] = value;
          e.properties[prop] = arr;
          applyEntryToThree(e);
        }
        const valEl = inp.closest('.field') && inp.closest('.field').querySelector('.val');
        if (valEl) valEl.textContent = value.toFixed(3);
      });
    });
    const flags = $('matFlags');
    if (flags) flags.addEventListener('change', () => {
      const val = flags.value.trim() || '0x0';
      const targets = state.syncAllMaterials ? uniqueMaterialEntries() : [entry];
      for (const e of targets) { e.flagsHex = val; e.flags = parseInt(val, 16) || 0; }
      updateMaterialPanel();
    });
  }
}

// --------------------------------------------------------------- UI: cel ----
function renderCelEditor() {
  const host = $('celEditor');
  if (host.dataset.built === '1') {
    syncCelUI();
    return;
  }
  host.dataset.built = '1';
  host.innerHTML = `
    <div class="field-head"><label class="check-line"><input type="checkbox" id="celEnabled"> 启用卡通渲染（实时预览）</label><button type="button" class="mini-btn" data-reset-cel="enabled" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
    <div class="hint">Toon 色阶是实时预览；导出卡通包会生成黑色反向壳描边，并写回材质面板里的 MDF 参数。开启电镀预览时，卡通模式会使用电镀 PBR 材质 + 黑色描边，两种效果同时显示。</div>
    <div class="hint" id="celDetectHint" style="display:none"></div>
    <div class="field">
      <div class="field-head"><label>描边厚度</label><span class="val" id="celThickVal">7.5 mm</span><button type="button" class="mini-btn" data-reset-cel="thickness" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
      <input type="range" id="celThickness" min="0" max="20" step="0.5" value="7.5">
    </div>
    <div class="field">
      <div class="field-head"><label>Toon 色阶</label><span class="val" id="celStepsVal">3</span><button type="button" class="mini-btn" data-reset-cel="steps" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
      <input type="range" id="celSteps" min="2" max="6" step="1" value="3">
    </div>
    <div class="field">
      <div class="field-head"><label>阴影亮度</label><span class="val" id="celShadowVal">0.35</span><button type="button" class="mini-btn" data-reset-cel="shadow" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
      <input type="range" id="celShadow" min="0.05" max="0.9" step="0.05" value="0.35">
    </div>
    <div class="cel-color-row">
      <label>描边预览色</label>
      <input type="color" id="celColor" value="#000000">
      <span class="hint" style="margin:0">导出为黑色</span>
      <button type="button" class="mini-btn" data-reset-cel="color" style="font-size:10px;padding:2px 5px;">恢复默认</button>
    </div>
    <div class="hint">在左侧图层列表里可逐层勾选“描边”；导出卡通包时可配合上传的 prefab 自动挂第二个 Mesh。</div>

    <div class="panel-head" style="padding:14px 0 6px;"><h2>光照</h2><span class="muted">实时预览</span></div>
    <div class="light-presets" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">
      <button class="btn" id="lightReset">默认</button>
      <button class="btn" id="lightWarm">暖金</button>
      <button class="btn" id="lightCool">冷银</button>
      <button class="btn" id="lightBright">高亮</button>
    </div>
    <div class="field"><div class="field-head"><label>主光强度</label><span class="val" id="lightKeyVal"></span><button type="button" class="mini-btn" data-reset-light="key" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightKey" min="0" max="6" step="0.05"></div>
    <div class="field"><div class="field-head"><label>补光强度</label><span class="val" id="lightFillVal"></span><button type="button" class="mini-btn" data-reset-light="fill" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightFill" min="0" max="4" step="0.05"></div>
    <div class="field"><div class="field-head"><label>轮廓光强度</label><span class="val" id="lightRimVal"></span><button type="button" class="mini-btn" data-reset-light="rim" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightRim" min="0" max="5" step="0.05"></div>
    <div class="field"><div class="field-head"><label>环境光强度</label><span class="val" id="lightHemiVal"></span><button type="button" class="mini-btn" data-reset-light="hemi" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightHemi" min="0" max="3" step="0.05"></div>
    <div class="field"><div class="field-head"><label>环境反射强度</label><span class="val" id="lightEnvVal"></span><button type="button" class="mini-btn" data-reset-light="env" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightEnv" min="0" max="4" step="0.05"></div>
    <div class="field"><div class="field-head"><label>曝光</label><span class="val" id="lightExposureVal"></span><button type="button" class="mini-btn" data-reset-light="exposure" style="font-size:10px;padding:2px 5px;">恢复默认</button></div><input type="range" id="lightExposure" min="0.4" max="2.5" step="0.05"></div>
    <div class="cel-color-row"><label>主光颜色</label><input type="color" id="lightKeyColor"><button type="button" class="mini-btn" data-reset-light="keyColor" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
    <div class="cel-color-row"><label>补光颜色</label><input type="color" id="lightFillColor"><button type="button" class="mini-btn" data-reset-light="fillColor" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
    <div class="cel-color-row"><label>轮廓光颜色</label><input type="color" id="lightRimColor"><button type="button" class="mini-btn" data-reset-light="rimColor" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
    <div class="cel-color-row"><label>天空环境光</label><input type="color" id="lightHemiSky"><button type="button" class="mini-btn" data-reset-light="hemiSky" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
    <div class="cel-color-row"><label>地面环境光</label><input type="color" id="lightHemiGround"><button type="button" class="mini-btn" data-reset-light="hemiGround" style="font-size:10px;padding:2px 5px;">恢复默认</button></div>
  `;
  $('celEnabled').addEventListener('change', (e) => setCelEnabled(e.target.checked));
  $('celThickness').addEventListener('input', (e) => {
    state.cel.thickness = Number(e.target.value);
    state.outlineMaterial.uniforms.uThickness.value = state.cel.thickness / 1000;
    $('celThickVal').textContent = state.cel.thickness.toFixed(1) + ' mm';
    refreshAllLayers();
  });
  $('celSteps').addEventListener('input', (e) => {
    state.cel.steps = Number(e.target.value);
    $('celStepsVal').textContent = String(state.cel.steps);
    updateGradient();
  });
  $('celShadow').addEventListener('input', (e) => {
    state.cel.shadow = Number(e.target.value);
    $('celShadowVal').textContent = state.cel.shadow.toFixed(2);
    updateGradient();
  });
  $('celColor').addEventListener('input', (e) => {
    state.cel.outlineColor = e.target.value;
    state.outlineMaterial.uniforms.uColor.value.set(state.cel.outlineColor);
  });

  const bindLightRange = (id, key) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener('input', () => {
      state.lighting[key] = Number(el.value);
      applyLighting();
      syncLightingUI();
    });
  };
  bindLightRange('lightKey', 'key');
  bindLightRange('lightFill', 'fill');
  bindLightRange('lightRim', 'rim');
  bindLightRange('lightHemi', 'hemi');
  bindLightRange('lightEnv', 'env');
  bindLightRange('lightExposure', 'exposure');
  const bindLightColor = (id, key) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener('input', () => {
      state.lighting[key] = el.value;
      applyLighting();
    });
  };
  bindLightColor('lightKeyColor', 'keyColor');
  bindLightColor('lightFillColor', 'fillColor');
  bindLightColor('lightRimColor', 'rimColor');
  bindLightColor('lightHemiSky', 'hemiSky');
  bindLightColor('lightHemiGround', 'hemiGround');
  $('lightReset').addEventListener('click', () => setLightingPreset('default'));
  $('lightWarm').addEventListener('click', () => setLightingPreset('warm'));
  $('lightCool').addEventListener('click', () => setLightingPreset('cool'));
  $('lightBright').addEventListener('click', () => setLightingPreset('bright'));
  host.querySelectorAll('[data-reset-light]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const k = btn.dataset.resetLight;
      state.lighting[k] = LIGHT_PRESETS.default[k];
      applyLighting();
      syncLightingUI();
    });
  });
  host.querySelectorAll('[data-reset-cel]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const k = btn.dataset.resetCel;
      if (k === 'enabled') {
        setCelEnabled(CEL_DEFAULTS.enabled);
      } else if (k === 'color') {
        state.cel.outlineColor = CEL_DEFAULTS.outlineColor;
        syncCelUI();
      } else {
        state.cel[k] = CEL_DEFAULTS[k];
        if (k === 'thickness') {
          state.outlineMaterial.uniforms.uThickness.value = state.cel.thickness / 1000;
          refreshAllLayers();
        }
        if (k === 'steps' || k === 'shadow') updateGradient();
        syncCelUI();
      }
    });
  });
  syncCelUI();
  syncLightingUI();
}

const CEL_DEFAULTS = { enabled: false, thickness: 7.5, steps: 3, shadow: 0.35, outlineColor: '#000000' };

const LIGHT_PRESETS = {
  default: { key: 2.0, fill: 0.8, rim: 0.8, hemi: 0.6, env: 1.4, exposure: 1.15, keyColor: '#fff4e6', fillColor: '#bfd4ff', rimColor: '#ffffff', hemiSky: '#ffffff', hemiGround: '#3a3f45' },
  warm: { key: 2.4, fill: 0.6, rim: 1.2, hemi: 0.45, env: 1.5, exposure: 1.15, keyColor: '#ffd9a0', fillColor: '#8fb0ff', rimColor: '#ff9a3c', hemiSky: '#ffe6c0', hemiGround: '#2a1f16' },
  cool: { key: 2.2, fill: 1.0, rim: 1.0, hemi: 0.6, env: 1.6, exposure: 1.1, keyColor: '#eef4ff', fillColor: '#cfe0ff', rimColor: '#ffffff', hemiSky: '#e8f2ff', hemiGround: '#232a35' },
  bright: { key: 2.8, fill: 1.1, rim: 1.2, hemi: 0.8, env: 1.8, exposure: 1.3, keyColor: '#fff8ee', fillColor: '#dbe8ff', rimColor: '#ffffff', hemiSky: '#ffffff', hemiGround: '#4a4f57' },
};

function setLightingPreset(name) {
  const p = LIGHT_PRESETS[name] || LIGHT_PRESETS.default;
  Object.assign(state.lighting, p);
  applyLighting();
  syncLightingUI();
  toast('已切换光照：' + ({ default: '默认', warm: '暖金', cool: '冷银', bright: '高亮' }[name] || name), 'good');
}

function syncLightingUI() {
  const L = state.lighting;
  const setRange = (id, valId, v) => {
    const el = $(id); const vl = $(valId);
    if (el) el.value = String(v);
    if (vl) vl.textContent = Number(v).toFixed(2);
  };
  setRange('lightKey', 'lightKeyVal', L.key);
  setRange('lightFill', 'lightFillVal', L.fill);
  setRange('lightRim', 'lightRimVal', L.rim);
  setRange('lightHemi', 'lightHemiVal', L.hemi);
  setRange('lightEnv', 'lightEnvVal', L.env);
  setRange('lightExposure', 'lightExposureVal', L.exposure);
  const setColor = (id, v) => { const el = $(id); if (el) el.value = v; };
  setColor('lightKeyColor', L.keyColor || '#fff4e6');
  setColor('lightFillColor', L.fillColor || '#bfd4ff');
  setColor('lightRimColor', L.rimColor || '#ffffff');
  setColor('lightHemiSky', L.hemiSky || '#ffffff');
  setColor('lightHemiGround', L.hemiGround || '#3a3f45');
}

function syncCelUI() {
  const top = $('celToggleTop');
  const panel = $('celEnabled');
  if (top) top.checked = !!state.cel.enabled;
  if (panel) panel.checked = !!state.cel.enabled;
  const thick = $('celThickness');
  if (thick) thick.value = String(state.cel.thickness);
  const tv = $('celThickVal'); if (tv) tv.textContent = Number(state.cel.thickness).toFixed(1) + ' mm';
  const steps = $('celSteps');
  if (steps) steps.value = String(state.cel.steps);
  const sv = $('celStepsVal'); if (sv) sv.textContent = String(state.cel.steps);
  const shadow = $('celShadow');
  if (shadow) shadow.value = String(state.cel.shadow);
  const shv = $('celShadowVal'); if (shv) shv.textContent = Number(state.cel.shadow).toFixed(2);
  const col = $('celColor'); if (col) col.value = state.cel.outlineColor;
  const dh = $('celDetectHint');
  if (dh) {
    if (state.builtinCel) {
      dh.style.display = 'block';
      dh.textContent = '检测到内置卡通渲染：' + (state.celReasons || []).slice(0, 2).join('；') + '。已自动开启，可取消勾选关闭。';
    } else {
      dh.style.display = 'none';
    }
  }
  if (state.outlineMaterial) {
    state.outlineMaterial.uniforms.uThickness.value = state.cel.thickness / 1000;
    state.outlineMaterial.uniforms.uColor.value.set(state.cel.outlineColor);
  }
  syncLightingUI();
}

function setCelEnabled(on) {
  state.cel.enabled = !!on;
  syncCelUI();
  refreshAllLayers();
}

// -------------------------------------------------------------- modals ------
function openModal(title, html) {
  $('modalTitle').textContent = title;
  $('modalBody').innerHTML = html;
  $('modal').classList.remove('hidden');
}
function closeModal() {
  $('modal').classList.add('hidden');
}

function fileRole(name) {
  const low = name.toLowerCase();
  if (low.endsWith('.zip')) return ['zip', 'ZIP'];
  if (low.includes('.mesh')) return ['mesh', 'MESH'];
  if (low.includes('.mdf2')) return ['mdf', 'MDF'];
  if (low.includes('.pfb')) return ['pfb', 'PFB'];
  if (low.includes('.tex') || low.endsWith('.png') || low.endsWith('.jpg') || low.endsWith('.jpeg') || low.endsWith('.webp')) return ['tex', 'TEX'];
  return ['?', 'FILE'];
}

function renderModalFiles() {
  const host = $('fileList');
  if (!host) return;
  if (!state.selectedFiles.length) {
    host.innerHTML = '<div class="file-item"><span class="fname muted">尚未选择文件</span></div>';
    return;
  }
  const rows = state.selectedFiles.map((f) => {
    const [role, label] = fileRole(f.name);
    return `<div class="file-item"><span class="fname">${esc(f.name)}</span><span class="role ${role}">${label}</span></div>`;
  });
  host.innerHTML = rows.join('');
}

function openImportModal(files = null) {
  if (files) state.selectedFiles = files;
  openModal('导入模型', `
    <p class="import-hint">选择模型文件或整个散包 zip。支持 <b>.mesh</b> + <b>.mdf2</b>，可选 <b>.tex.28 / png</b> 贴图和 <b>.pfb.17</b> prefab。导入后左侧显示材质层，中间实时预览，右侧调材质与卡通渲染。</p>
    <div class="btn-row">
      <button class="btn primary" id="chooseFiles">选择文件 / 散包 zip</button>
    </div>
    <div class="file-list" id="fileList"></div>
    <div class="import-option">
      <label>zip 内模型名（可选，例如 f_wst279）</label>
      <input type="text" id="zipSelect" placeholder="选择散包 zip 且里面有多个模型时填写">
    </div>
    <div class="btn-row">
      <button class="btn primary" id="startImport">开始导入</button>
      <button class="btn ghost" id="cancelImport">取消</button>
    </div>
  `);
  renderModalFiles();
  $('chooseFiles').addEventListener('click', () => { $('fileInput').value = ''; $('fileInput').click(); });
  $('cancelImport').addEventListener('click', closeModal);
  $('startImport').addEventListener('click', startImportFromModal);
}

function openExportModal() {
  if (!state.sid) { toast('请先导入模型', 'error'); return; }
  const prefabInfo = state.meta.prefabName ? `已上传 prefab：${esc(state.meta.prefabName)}` : '未上传 prefab（卡通包只导出描边外壳文件，不自动修改 prefab）';
  openModal('导出模型', `
    <div class="export-card">
      <div class="export-opt">
        <b>标准模型包（.zip）</b>
        <span>导出修改后的 mesh + mdf2，包含材质层显示/隐藏、顺序、改绑和材质参数修改。</span>
        <button class="btn" id="expStandard">导出标准包</button>
      </div>
      <div class="export-opt">
        <b>卡通渲染包（.zip）</b>
        <span>额外生成黑色反向壳描边 mesh + dummy 材质；如上传了 prefab 且生成了描边，会自动注入第二个 via.render.Mesh。</span>
        <button class="btn primary" id="expCel">导出卡通包</button>
      </div>
      <div class="hint">${prefabInfo}<br>卡通预览中的 Toon 色阶是查看效果；MHRise 导出包由黑色描边外壳 + 材质参数修改实现卡通描边。</div>
    </div>
  `);
  $('expStandard').addEventListener('click', () => exportProject(false));
  $('expCel').addEventListener('click', () => exportProject(true));
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const s = String(reader.result || '');
      const i = s.indexOf(',');
      resolve(i >= 0 ? s.slice(i + 1) : s);
    };
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}

async function importFilesPayload(files, zipSelect, choice) {
  if (!state.engineReady) throw new Error('编辑引擎启动中，请稍等几秒再试');
  let res;
  if (files.length === 1) {
    // 单文件直接传二进制：避免 WebView 里 20MB+ zip 做 base64/JSON 时失败。
    const qs = new URLSearchParams({ name: files[0].name, zipSelect: zipSelect || '' });
    if (choice !== undefined && choice !== null) qs.set('choice', String(choice));
    res = await fetch(apiUrl('/api/import_raw?' + qs.toString()), {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: files[0],
    });
  } else {
    const arr = [];
    for (const f of files) {
      arr.push({ name: f.name, data: await fileToBase64(f) });
    }
    res = await fetch(apiUrl('/api/import'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ files: arr, zipSelect: zipSelect || '', choice: choice === undefined ? null : choice }),
    });
  }
  let data;
  try { data = await res.json(); } catch (e) { throw new Error('服务器返回异常（' + res.status + '）'); }
  if (!res.ok) throw new Error(data.error || ('导入失败（' + res.status + '）'));
  return data;
}

async function startImportFromModal() {
  if (!state.selectedFiles.length) { toast('请先选择文件', 'error'); return; }
  const zipSelect = $('zipSelect') ? $('zipSelect').value.trim() : '';
  setBusy(true);
  const btn = $('startImport');
  if (btn) { btn.disabled = true; btn.textContent = '导入中…'; }
  try {
    const data = await importFilesPayload(state.selectedFiles, zipSelect);
    closeModal();
    state.selectedFiles = [];
    $('fileInput').value = '';
    loadProject(data);
    toast('导入完成', 'good');
  } catch (e) {
    toast(e.message || String(e), 'error');
    if (btn) { btn.disabled = false; btn.textContent = '开始导入'; }
  } finally {
    setBusy(false);
  }
}

async function loadDemo() {
  if (state.busy) return;
  setBusy(true);
  try {
    if (!state.engineReady && window.__DEMO_PREVIEW) {
      loadProject(Object.assign({}, window.__DEMO_PREVIEW, { __preview: true }));
      toast('示例模型已显示（编辑引擎启动中…）', 'good');
      return;
    }
    const res = await fetch(apiUrl('/api/demo'));
    let data;
    try { data = await res.json(); } catch (e) { throw new Error('示例接口异常'); }
    if (!res.ok) throw new Error(data.error || '示例加载失败');
    loadProject(data);
    toast('已加载示例模型', 'good');
  } catch (e) {
    toast(e.message || String(e), 'error');
  } finally {
    setBusy(false);
  }
}

function buildExportPayload(forceCel) {
  const seen = new Set();
  const materials = [];
  for (const entry of state.meshMaterials) {
    if (!entry || entry.mdfIndex === null || entry.mdfIndex === undefined) continue;
    if (seen.has(entry.mdfIndex)) continue;
    seen.add(entry.mdfIndex);
    materials.push({
      index: entry.mdfIndex,
      properties: entry.properties || {},
      flagsHex: entry.flagsHex || '0x0',
    });
  }
  const layers = state.layers.map(l => ({
    submeshIndex: l.id,
    materialIndex: Number(l.materialIndex),
    visible: l.visible !== false,
    outline: l.outline !== false,
  }));
  return {
    sid: state.sid,
    edits: {
      layers,
      materials,
      cel: {
        enabled: !!forceCel,
        thickness: state.cel.thickness,
        steps: state.cel.steps,
        shadow: state.cel.shadow,
        outlineColor: state.cel.outlineColor,
      },
    },
  };
}

async function exportProject(celEnabled) {
  if (!state.sid) {
    toast(state.previewPendingSid ? '编辑引擎启动中，请稍等几秒' : '请先导入模型', 'error');
    return;
  }
  setBusy(true);
  closeModal();
  toast(celEnabled ? '正在生成卡通包…' : '正在导出模型包…');
  try {
    const res = await fetch(apiUrl('/api/export'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildExportPayload(celEnabled)),
    });
    if (!res.ok) {
      let msg = '导出失败（' + res.status + '）';
      try { const j = await res.json(); if (j.error) msg = j.error; } catch (e) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    let warnings = [];
    const wh = res.headers.get('X-ModStudio-Warnings');
    if (wh) { try { warnings = JSON.parse(wh); } catch (e) {} }
    const filename = celEnabled ? 'mhrise_cartoon_export.zip' : 'mhrise_model_export.zip';
    if (window.MHRSApp && typeof window.MHRSApp.saveFile === 'function') {
      // Android WebView 不能可靠地下载 blob，改由原生层写入“下载/DSH-Go”。
      const buf = await blob.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let binary = '';
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
      }
      const result = String(window.MHRSApp.saveFile(filename, btoa(binary)));
      if (result.indexOf('OK:') !== 0) throw new Error('保存失败：' + result);
      toast('已保存到 ' + result.slice(3) + (warnings.length ? '；' + warnings[0] : ''), 'good');
    } else {
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      toast('导出完成' + (warnings.length ? '；' + warnings[0] : ''), 'good');
    }
  } catch (e) {
    toast(e.message || String(e), 'error');
  } finally {
    setBusy(false);
  }
}

// ------------------------------------------------------------- UI: misc -----
let toastTimer = null;
function showRenderError(msg) {
  try { saveDebug('render-error', msg); } catch (e) {}
  let d = document.getElementById('renderError');
  if (!d) {
    d = document.createElement('div');
    d.id = 'renderError';
    d.style.cssText = 'position:fixed;left:8px;right:8px;top:56px;z-index:99999;background:#7a1f1f;color:#fff;padding:8px;border-radius:8px;font-size:12px;white-space:pre-wrap;line-height:1.4;';
    document.body.appendChild(d);
  }
  d.textContent = String(msg);
  d.style.display = '';
}

function toast(msg, type = '') {
  const el = $('toast');
  el.textContent = msg;
  el.className = 'toast ' + type;
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 4200);
}

function setBusy(busy) {
  state.busy = !!busy;
  for (const id of ['btnImport', 'btnDemo', 'btnExport', 'emptyImport']) {
    const el = $(id);
    if (el) el.disabled = !!busy;
  }
  document.body.style.cursor = busy ? 'progress' : '';
}

function currentMobilePanel() {
  const tab = document.body.dataset.tab;
  return tab === 'layers' ? $('panelLayers') : $('panelRight');
}

function mobilePanelKey(panel) {
  if (panel && panel.id === 'panelLayers') return 'layers';
  if (document.body.dataset.tab === 'cel') return 'cel';
  if (document.body.dataset.tab === 'electroplate') return 'electroplate';
  if (document.body.dataset.tab === 'skeleton') return 'skeleton';
  return 'material';
}

function clearPanelInlineStyles() {
  for (const p of [$('panelLayers'), $('panelRight')]) {
    if (!p) continue;
    p.style.height = '';
    p.style.maxHeight = '';
    p.style.transform = '';
    p.style.transition = '';
  }
}

function applyMobilePanelStyle(tab) {
  const narrow = window.matchMedia('(max-width: 1000px)').matches;
  if (!narrow) { clearPanelInlineStyles(); return; }
  const t = tab || document.body.dataset.tab || 'layers';
  clearPanelInlineStyles();
  if (state.panelCollapsed) {
    const target = t === 'layers' ? $('panelLayers') : $('panelRight');
    if (target) target.style.transform = 'translateY(120%)';
    return;
  }
  const target = t === 'layers' ? $('panelLayers') : $('panelRight');
  if (!target) return;
  const maxH = Math.round(window.innerHeight * 0.86);
  const saved = Number(state.panelHeights[t]) || Math.round(window.innerHeight * 0.44);
  const h = Math.max(90, Math.min(saved, maxH));
  target.style.height = h + 'px';
  target.style.maxHeight = h + 'px';
}

function initPanelDrag(panel) {
  if (!panel) return;
  const handle = panel.querySelector('.panel-handle');
  if (!handle) return;
  let dragging = false, startY = 0, startH = 0, key = '';
  const onDown = (e) => {
    if (!window.matchMedia('(max-width: 1000px)').matches) return;
    dragging = true;
    startY = e.clientY;
    startH = panel.getBoundingClientRect().height;
    key = mobilePanelKey(panel);
    document.body.classList.add('panel-dragging');
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    e.preventDefault();
  };
  const onMove = (e) => {
    if (!dragging) return;
    const dy = startY - e.clientY;
    const maxH = Math.round(window.innerHeight * 0.88);
    const nh = Math.max(0, Math.min(startH + dy, maxH));
    panel.style.transition = 'none';
    panel.style.transform = 'translateY(0)';
    panel.style.height = nh + 'px';
    panel.style.maxHeight = nh + 'px';
    e.preventDefault();
  };
  const onUp = (e) => {
    if (!dragging) return;
    dragging = false;
    document.body.classList.remove('panel-dragging');
    try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
    const h = panel.getBoundingClientRect().height;
    const collapseLimit = Math.max(70, Math.round(window.innerHeight * 0.1));
    panel.style.transition = '';
    if (h < collapseLimit) {
      state.panelCollapsed = true;
      panel.style.height = '';
      panel.style.maxHeight = '';
      panel.style.transform = 'translateY(120%)';
    } else {
      state.panelCollapsed = false;
      const maxH = Math.round(window.innerHeight * 0.86);
      const hh = Math.max(90, Math.min(h, maxH));
      state.panelHeights[key] = hh;
      panel.style.height = hh + 'px';
      panel.style.maxHeight = hh + 'px';
      panel.style.transform = 'translateY(0)';
    }
  };
  handle.addEventListener('pointerdown', onDown);
  handle.addEventListener('pointermove', onMove);
  handle.addEventListener('pointerup', onUp);
  handle.addEventListener('pointercancel', onUp);
}

function setMobileTab(tab) {
  document.body.dataset.tab = tab;
  document.querySelectorAll('#mobileTabs button').forEach(b => {
    b.classList.toggle('active', b.dataset.tab === tab);
  });
  state.panelCollapsed = false;
  if (tab === 'material') updateMaterialPanel();
  if (tab === 'cel') { renderCelEditor(); syncCelUI(); }
  if (tab === 'electroplate') renderElectroplateTab();
  if (tab === 'skeleton') renderSkeletonTab();
  applyMobilePanelStyle(tab);
}

function initSafeRangeInputs() {
  if (window.__safeRangesInstalled) return;
  window.__safeRangesInstalled = true;
  document.addEventListener('pointerdown', (e) => {
    const inp = e.target && e.target.closest ? e.target.closest('input[type=range]') : null;
    if (!inp) return;
    const rect = inp.getBoundingClientRect();
    const min = Number(inp.min || 0);
    const max = Number(inp.max || 100);
    const ratio = (Number(inp.value) - min) / ((max - min) || 1);
    const pad = 9;
    const thumbX = rect.left + pad + ratio * Math.max(0, rect.width - pad * 2);
    const hit = Math.max(20, Math.min(30, rect.height));
    if (Math.abs(e.clientX - thumbX) > hit) {
      const prev = inp.value;
      const onInput = (ev) => {
        inp.value = prev;
        ev.stopImmediatePropagation();
        ev.preventDefault();
      };
      const restore = () => {
        inp.value = prev;
        inp.removeEventListener('input', onInput, true);
        inp.removeEventListener('pointerup', restore);
        inp.removeEventListener('pointercancel', restore);
      };
      inp.addEventListener('input', onInput, true);
      inp.addEventListener('pointerup', restore);
      inp.addEventListener('pointercancel', restore);
    }
  }, true);
}

function initUI() {
  $('btnImport').addEventListener('click', pickImportFiles);
  $('emptyImport').addEventListener('click', pickImportFiles);
  $('btnExport').addEventListener('click', openExportModal);
  $('btnFit').addEventListener('click', fitCamera);
  $('modalClose').addEventListener('click', closeModal);
  $('modal').addEventListener('click', (e) => { if (e.target === $('modal')) closeModal(); });
  $('celToggleTop').addEventListener('change', (e) => setCelEnabled(e.target.checked));

  $('fileInput').addEventListener('change', (e) => {
    state.selectedFiles = Array.from(e.target.files || []);
    if (state.selectedFiles.length) importSelectedFilesNow();
  });

  document.querySelectorAll('#mobileTabs button').forEach(b => {
    b.addEventListener('click', () => {
      const tab = b.dataset.tab;
      if (window.matchMedia('(max-width: 1000px)').matches && document.body.dataset.tab === tab) {
        state.panelCollapsed = !state.panelCollapsed;
        applyMobilePanelStyle(tab);
      } else {
        state.panelCollapsed = false;
        setMobileTab(tab);
      }
    });
  });
  initPanelDrag($('panelLayers'));
  initPanelDrag($('panelRight'));
  window.addEventListener('resize', () => applyMobilePanelStyle(document.body.dataset.tab));
  applyMobilePanelStyle(document.body.dataset.tab);

  // Drag & drop files onto the page.
  window.addEventListener('dragover', (e) => { e.preventDefault(); });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    state.selectedFiles = files;
    if (state.engineReady) importSelectedFilesNow();
    else toast('编辑引擎启动中，请稍等几秒', 'error');
  });

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('modal').classList.contains('hidden')) closeModal();
  });
  initSafeRangeInputs();
}

function pickImportFiles() {
  if (state.busy) return;
  if (!state.engineReady) { toast('编辑引擎启动中，请稍等几秒', 'error'); return; }
  if (window.MHRSApp && typeof MHRSApp.pickModelFile === 'function') {
    // App 内走原生文件选择器：Android 直接读文件并上传后端，绕过 WebView 的 input[type=file]。
    state.nativeMode = true;
    setBusy(true);
    toast('请选择模型文件…');
    saveDebug('native-pick', 'open native picker');
    try {
      MHRSApp.pickModelFile();
    } catch (e) {
      setBusy(false);
      state.nativeMode = false;
      toast('无法打开文件选择器：' + (e.message || e), 'error');
      saveDebug('native-pick-error', e.stack || String(e));
    }
    return;
  }
  $('fileInput').value = '';
  $('fileInput').click();
}

function saveDebug(tag, text) {
  // 发布版不向下载目录写调试日志；只保留控制台调试信息。
  try { console.debug('[' + tag + '] ' + String(text).slice(0, 1000)); } catch (e) {}
}

window.__nativeImportReady = async function () {
  try {
    const res = await fetch('native-import-result?t=' + Date.now(), { cache: 'no-store' });
    const data = await res.json();
    if (data.error) {
      setBusy(false);
      toast(data.error, 'error');
      saveDebug('native-error', data.error);
      return;
    }
    if (data.needsChoice) {
      setBusy(false);
      saveDebug('native-choices', JSON.stringify(data.choices || []));
      showModelChoices(data.choices || []);
      return;
    }
    saveDebug('native-session', JSON.stringify({ sid: data.sid, layers: data.layers && data.layers.length, meta: data.meta, warnings: data.warnings }).slice(0, 4000));
    loadProject(data);
    state.nativeMode = false;
    setBusy(false);
    toast('导入完成，已显示模型', 'good');
  } catch (e) {
    setBusy(false);
    toast('导入失败：' + (e.message || e), 'error');
    saveDebug('native-fetch-error', e.stack || String(e));
  }
};

async function importSelectedFilesNow(choice) {
  if (state.busy) return;
  const files = state.selectedFiles.slice();
  if (!files.length) return;
  setBusy(true);
  closeModal();
  toast('正在导入模型…');
  try {
    const data = await importFilesPayload(files, '', choice);
    if (data && data.needsChoice) {
      setBusy(false);
      showModelChoices(data.choices || []);
      return;
    }
    loadProject(data);
    state.selectedFiles = [];
    $('fileInput').value = '';
    toast('导入完成，已显示模型', 'good');
  } catch (e) {
    toast(e.message || String(e), 'error');
  } finally {
    setBusy(false);
  }
}

function showModelChoices(choices) {
  const rows = choices.map((c) => {
    const label = String(c.label || ('部件 ' + c.index));
    return '<button class="btn" data-choice="' + esc(String(c.index)) + '" style="width:100%;text-align:left;margin:4px 0;">' +
      esc(label) + '</button>';
  }).join('');
  openModal('选择要编辑的模型', '<p class="import-hint">检测到多个模型/部件，点一个开始编辑：</p><div class="choice-list">' + rows + '</div>');
  document.querySelectorAll('#modalBody [data-choice]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const c = btn.getAttribute('data-choice');
      if (state.nativeMode && window.MHRSApp && typeof MHRSApp.nativeImportChoice === 'function') {
        setBusy(true);
        closeModal();
        toast('正在导入模型…');
        saveDebug('native-choice', c);
        try { MHRSApp.nativeImportChoice(c); } catch (e) { setBusy(false); toast('导入失败：' + (e.message || e), 'error'); }
      } else {
        importSelectedFilesNow(c);
      }
    });
  });
}

// ------------------------------------------------------------------ boot ----
function setEngineState(text, ready) {
  const el = $('engineState');
  if (!el) return;
  el.textContent = text || '';
  el.style.color = ready ? '#64d69a' : '#f0a52a';
  el.style.display = text ? '' : 'none';
}

async function checkEngine() {
  if (state.engineReady) return true;
  try {
    const res = await fetch(apiUrl('/api/health'), { cache: 'no-store' });
    if (!res.ok) throw new Error('not ready');
    const j = await res.json();
    if (!j || !j.ok) throw new Error('not ready');
    if (state.previewPendingSid && window.__DEMO_PREVIEW) {
      try {
        const dres = await fetch(apiUrl('/api/demo'));
        if (!dres.ok) throw new Error('demo not ready');
        const d = await dres.json();
        if (!d || !d.sid) throw new Error('demo no sid');
        state.sid = d.sid;
        state.previewPendingSid = false;
        state.meta = d.meta || state.meta;
        state.warnings = d.warnings || state.warnings;
      } catch (e) {
        setTimeout(pollEngine, 600);
        return false;
      }
    }
    state.engineReady = true;
    state.engineErrorShown = false;
    setEngineState('引擎已就绪', true);
    toast('编辑引擎已就绪', 'good');
    return true;
  } catch (e) {
    state.engineReady = false;
    if (!state.engineErrorShown) setEngineState('引擎启动中…', false);
    return false;
  }
}

function pollEngine() {
  checkEngine().then((ok) => { if (!ok) setTimeout(pollEngine, 700); });
}

window.__setEngineStatus = function (text) {
  if (!state.engineErrorShown && !state.engineReady) setEngineState(String(text || ''), false);
};

window.__showEngineError = function (msg) {
  state.engineErrorShown = true;
  setEngineState('引擎启动失败', false);
  toast(String(msg || '编辑引擎启动失败'), 'error');
};
window.__engineReadyNow = function () { if (!state.engineReady) checkEngine(); };

try {
  initThree();
  initUI();
  renderCelEditor();
  syncCelUI();
  pollEngine();
  window.__mhrsBooted = true;
} catch (e) {
  console.error(e);
  document.body.innerHTML = '<pre style="color:#ff9b9b;padding:18px;white-space:pre-wrap;">WebGL / 应用初始化失败：' + esc(e.message || e) + '</pre>';
}

window.__mhrsLoadProject = loadProject;
window.__mhrsState = state;

"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";

/**
 * A field of points that stands in for a repository's files.
 * Four layouts are blended by a "stage" value that follows the page scroll:
 *   0 scattered files  ->  1 folders (clusters)  ->  2 import graph (links appear)  ->  3 lens ring
 * Pass `fixedStage` to pin the scene (used behind the auth forms).
 */

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function gaussian(rand) {
  return (rand() + rand() + rand() + rand() - 2) / 2;
}

function buildLayouts(count, wide) {
  const rand = rng(7);
  const shift = wide ? 3.6 : 0;
  const A = [], B = [], C = [], D = [];

  // A: loose cloud
  for (let i = 0; i < count; i++) {
    const dir = new THREE.Vector3(gaussian(rand), gaussian(rand) * 0.7, gaussian(rand)).normalize();
    const r = 3 + Math.pow(rand(), 0.65) * 7;
    A.push(dir.multiplyScalar(r).add(new THREE.Vector3(shift, 0, 0)));
  }

  // B: folders, a handful of tight clusters
  const centers = Array.from({ length: 8 }, (_, k) => {
    const angle = (k / 8) * Math.PI * 2 + 0.4;
    return new THREE.Vector3(shift + Math.cos(angle) * 5.2, Math.sin(angle) * 3.4, (rand() - 0.5) * 5);
  });
  for (let i = 0; i < count; i++) {
    const c = centers[i % centers.length];
    B.push(new THREE.Vector3(gaussian(rand) * 1.1, gaussian(rand) * 1.1, gaussian(rand) * 1.1).add(c));
  }

  // C: graph, clusters pulled inward around a few hubs so links read clearly
  const hubs = Array.from({ length: 5 }, (_, k) => {
    const angle = (k / 5) * Math.PI * 2;
    return new THREE.Vector3(shift + (wide ? 2 : 0) + Math.cos(angle) * 3.6, Math.sin(angle) * 2.6, Math.sin(angle * 2) * 2);
  });
  for (let i = 0; i < count; i++) {
    const hub = hubs[i % hubs.length];
    const spread = i < hubs.length ? 0 : 1.9;
    C.push(new THREE.Vector3(gaussian(rand), gaussian(rand), gaussian(rand)).multiplyScalar(spread).add(hub));
  }

  // D: a lens, the aperture the CTA looks through
  for (let i = 0; i < count; i++) {
    const t = (i / count) * Math.PI * 2 * 7;
    const ring = (i / count) * Math.PI * 2;
    const R = 4.4 + Math.sin(t) * 0.35;
    D.push(new THREE.Vector3(Math.cos(ring) * R + gaussian(rand) * 0.12, Math.sin(ring) * R + gaussian(rand) * 0.12, Math.cos(t) * 0.5));
  }
  return { A, B, C, D };
}

function nearestEdges(points, perNode) {
  const edges = new Set();
  for (let i = 0; i < points.length; i++) {
    const dists = [];
    for (let j = 0; j < points.length; j++) if (j !== i) dists.push([points[i].distanceToSquared(points[j]), j]);
    dists.sort((x, y) => x[0] - y[0]);
    for (let k = 0; k < perNode; k++) {
      const j = dists[k][1];
      edges.add(i < j ? `${i}-${j}` : `${j}-${i}`);
    }
  }
  return [...edges].map((e) => e.split("-").map(Number));
}

const POINT_VERT = /* glsl */ `
  attribute vec3 posB; attribute vec3 posC; attribute vec3 posD;
  attribute float aSize; attribute float aHot; attribute float aPhase;
  uniform vec4 uWeights; uniform float uTime; uniform float uPixel; uniform vec2 uPointer;
  varying float vHot; varying float vDepth;
  void main() {
    vec3 p = position * uWeights.x + posB * uWeights.y + posC * uWeights.z + posD * uWeights.w;
    p += vec3(sin(uTime * 0.4 + aPhase), cos(uTime * 0.35 + aPhase * 1.7), sin(uTime * 0.3 + aPhase * 0.6)) * 0.12;
    vec4 mv = modelViewMatrix * vec4(p, 1.0);
    float pulse = aHot > 0.5 ? 1.0 + 0.55 * sin(uTime * 2.2 + aPhase * 6.0) : 1.0;
    gl_PointSize = aSize * pulse * uPixel * (95.0 / -mv.z) * (aHot > 0.5 ? 1.9 : 1.0);
    vHot = aHot;
    vDepth = clamp((-mv.z - 4.0) / 18.0, 0.0, 1.0);
    gl_Position = projectionMatrix * mv;
  }
`;

const POINT_FRAG = /* glsl */ `
  varying float vHot; varying float vDepth;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    if (d > 0.5) discard;
    float core = smoothstep(0.5, 0.0, d);
    vec3 base = mix(vec3(0.57, 0.84, 1.0), vec3(0.72, 0.9, 1.0), vHot);
    float alpha = (core * 0.55 + core * core * 0.6) * mix(1.0, 0.4, vDepth) * (vHot > 0.5 ? 1.0 : 0.78);
    gl_FragColor = vec4(base, alpha);
  }
`;

const LINE_VERT = /* glsl */ `
  attribute vec3 posB; attribute vec3 posC; attribute vec3 posD;
  uniform vec4 uWeights; uniform float uTime;
  attribute float aPhase; varying float vDepth;
  void main() {
    vec3 p = position * uWeights.x + posB * uWeights.y + posC * uWeights.z + posD * uWeights.w;
    p += vec3(sin(uTime * 0.4 + aPhase), cos(uTime * 0.35 + aPhase * 1.7), sin(uTime * 0.3 + aPhase * 0.6)) * 0.12;
    vec4 mv = modelViewMatrix * vec4(p, 1.0);
    vDepth = clamp((-mv.z - 4.0) / 18.0, 0.0, 1.0);
    gl_Position = projectionMatrix * mv;
  }
`;

const LINE_FRAG = /* glsl */ `
  uniform float uLine; varying float vDepth;
  void main() { gl_FragColor = vec4(0.57, 0.84, 1.0, uLine * mix(0.55, 0.1, vDepth)); }
`;

function stageWeights(stage) {
  const s = Math.min(3, Math.max(0, stage));
  const i = Math.min(2, Math.floor(s));
  const f = s - i;
  const e = f * f * (3 - 2 * f); // smoothstep between adjacent layouts
  const w = [0, 0, 0, 0];
  w[i] = 1 - e;
  w[i + 1] = e;
  return w;
}

function pageStage() {
  const marks = [...document.querySelectorAll("[data-stage]")]
    .map((el) => {
      const r = el.getBoundingClientRect();
      return { stage: Number(el.dataset.stage), center: r.top + r.height / 2 };
    })
    .sort((a, b) => a.center - b.center);
  if (!marks.length) return 0;
  const mid = window.innerHeight / 2;
  if (mid <= marks[0].center) return marks[0].stage;
  for (let i = 0; i < marks.length - 1; i++) {
    const a = marks[i], b = marks[i + 1];
    if (mid <= b.center) return a.stage + ((mid - a.center) / (b.center - a.center)) * (b.stage - a.stage);
  }
  return marks[marks.length - 1].stage;
}

export default function CodeConstellation({ fixedStage = null }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
    } catch {
      return undefined; // no WebGL: the canvas's own CSS glow is the fallback
    }
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const wide = window.innerWidth >= 900;
    const count = window.innerWidth < 700 ? 240 : 420;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 80);
    camera.position.set(0, 0, 14);
    const group = new THREE.Group();
    scene.add(group);

    const { A, B, C, D } = buildLayouts(count, wide);
    const rand = rng(99);
    const flat = (list) => Float32Array.from(list.flatMap((v) => [v.x, v.y, v.z]));
    const sizes = Float32Array.from({ length: count }, () => 0.7 + rand() * 1.1);
    const phases = Float32Array.from({ length: count }, () => rand() * Math.PI * 2);
    const hot = new Float32Array(count);
    for (let i = 0; i < 16; i++) hot[Math.floor(rand() * count)] = 1;

    const pointGeometry = new THREE.BufferGeometry();
    pointGeometry.setAttribute("position", new THREE.BufferAttribute(flat(A), 3));
    pointGeometry.setAttribute("posB", new THREE.BufferAttribute(flat(B), 3));
    pointGeometry.setAttribute("posC", new THREE.BufferAttribute(flat(C), 3));
    pointGeometry.setAttribute("posD", new THREE.BufferAttribute(flat(D), 3));
    pointGeometry.setAttribute("aSize", new THREE.BufferAttribute(sizes, 1));
    pointGeometry.setAttribute("aHot", new THREE.BufferAttribute(hot, 1));
    pointGeometry.setAttribute("aPhase", new THREE.BufferAttribute(phases, 1));

    const uniforms = {
      uWeights: { value: new THREE.Vector4(1, 0, 0, 0) },
      uTime: { value: 0 },
      uPixel: { value: renderer.getPixelRatio() },
      uPointer: { value: new THREE.Vector2() },
      uLine: { value: 0 },
    };
    const pointMaterial = new THREE.ShaderMaterial({
      vertexShader: POINT_VERT, fragmentShader: POINT_FRAG, uniforms,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    group.add(new THREE.Points(pointGeometry, pointMaterial));

    // Links follow the graph layout (stage 2): each file connects to its nearest neighbours.
    const edges = nearestEdges(C, 2);
    const lineGeometry = new THREE.BufferGeometry();
    const pick = (list) => Float32Array.from(edges.flatMap(([a, b]) => [list[a].x, list[a].y, list[a].z, list[b].x, list[b].y, list[b].z]));
    lineGeometry.setAttribute("position", new THREE.BufferAttribute(pick(A), 3));
    lineGeometry.setAttribute("posB", new THREE.BufferAttribute(pick(B), 3));
    lineGeometry.setAttribute("posC", new THREE.BufferAttribute(pick(C), 3));
    lineGeometry.setAttribute("posD", new THREE.BufferAttribute(pick(D), 3));
    lineGeometry.setAttribute("aPhase", new THREE.BufferAttribute(Float32Array.from(edges.flatMap(([a, b]) => [phases[a], phases[b]])), 1));
    const lineMaterial = new THREE.ShaderMaterial({
      vertexShader: LINE_VERT, fragmentShader: LINE_FRAG, uniforms,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    group.add(new THREE.LineSegments(lineGeometry, lineMaterial));

    let stage = fixedStage ?? pageStage();
    let target = stage;
    const pointer = new THREE.Vector2();
    let width = 0, height = 0;

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };
    resize();

    const onScroll = () => { if (fixedStage === null) target = pageStage(); };
    const onPointer = (e) => {
      pointer.set((e.clientX / window.innerWidth) * 2 - 1, -((e.clientY / window.innerHeight) * 2 - 1));
    };
    window.addEventListener("resize", resize);
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("pointermove", onPointer, { passive: true });

    const draw = (time) => {
      const w = stageWeights(stage);
      uniforms.uWeights.value.set(w[0], w[1], w[2], w[3]);
      uniforms.uTime.value = time;
      // links fade in as the layout becomes a graph and recede into the lens
      uniforms.uLine.value = 0.05 + 0.17 * Math.max(0, 1 - stage) + 0.9 * Math.max(0, 1 - Math.abs(stage - 2) * 1.1);
      const faceLens = Math.min(1, Math.max(0, (stage - 2.3) / 0.6));
      const drift = reduced ? 0 : time * 0.045 + stage * 0.35;
      group.rotation.y = drift * (1 - faceLens) + (reduced ? 0 : Math.sin(time * 0.3) * 0.25) * faceLens;
      group.rotation.x = Math.sin(stage * 0.9) * 0.12;
      camera.position.x += ((pointer.x * 0.9) - camera.position.x) * 0.04;
      camera.position.y += ((pointer.y * 0.6) - camera.position.y) * 0.04;
      camera.position.z = 14 - Math.sin((stage / 3) * Math.PI) * 3.5 + (stage > 2.6 ? (stage - 2.6) * 2 : 0);
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
    };

    let raf = 0;
    let last = performance.now();
    let clock = 0;
    const frame = (now) => {
      raf = requestAnimationFrame(frame);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      stage += (target - stage) * (1 - Math.exp(-dt * 3.2));
      if (!reduced) clock += dt;
      draw(clock);
    };

    const start = () => { cancelAnimationFrame(raf); last = performance.now(); raf = requestAnimationFrame(frame); };
    const onVisibility = () => (document.hidden ? cancelAnimationFrame(raf) : start());
    document.addEventListener("visibilitychange", onVisibility);
    let redraw = null;
    if (reduced) {
      stage = target; // no easing: jump straight to the layout and redraw on scroll only
      draw(0);
      redraw = () => { stage = target; draw(0); };
      window.addEventListener("scroll", redraw, { passive: true });
      window.addEventListener("resize", redraw);
    } else {
      start();
    }

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("pointermove", onPointer);
      document.removeEventListener("visibilitychange", onVisibility);
      if (redraw) { window.removeEventListener("scroll", redraw); window.removeEventListener("resize", redraw); }
      pointGeometry.dispose(); lineGeometry.dispose(); pointMaterial.dispose(); lineMaterial.dispose();
      renderer.dispose();
    };
  }, [fixedStage]);

  return (
    <>
      <canvas
        ref={canvasRef}
        className="scene-canvas"
        style={{ background: "radial-gradient(60% 50% at 70% 40%, rgba(145,213,255,0.10), transparent 70%)" }}
        aria-hidden
      />
      <div className="scene-veil" aria-hidden />
    </>
  );
}

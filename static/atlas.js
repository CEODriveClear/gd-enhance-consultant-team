"use strict";

const atlasStages = [
  {id:"new", label:"New", x:-554, y:-106, color:"#85a3ff", shape:"●"},
  {id:"attempted", label:"Attempted", x:-382, y:168, color:"#b894ff", shape:"■"},
  {id:"engaged", label:"Engaged", x:-205, y:-178, color:"#66daf8", shape:"◆"},
  {id:"qualified", label:"Qualified", x:39, y:184, color:"#f094e0", shape:"▲"},
  {id:"booked", label:"Booked", x:225, y:-173, color:"#ffcd89", shape:"⬢"},
  {id:"won", label:"Won", x:428, y:155, color:"#77e8b5", shape:"✦"},
  {id:"lost", label:"Closed", x:563, y:-102, color:"#a9acc7", shape:"✚"},
];
const atlasInk = {text: "#18181b", muted: "#52525b", surface: "#ffffff", accent: "#2563eb"};

function syncAtlasColors() {
  const css = getComputedStyle(document.documentElement);
  const read = (name, fallback) => {
    const value = css.getPropertyValue(name).trim();
    return /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
  };
  for (const stage of atlasStages) stage.color = read("--stage-" + stage.id, stage.color);
  atlasInk.text = read("--text", atlasInk.text);
  atlasInk.muted = read("--text-muted", atlasInk.muted);
  atlasInk.surface = read("--surface", atlasInk.surface);
  atlasInk.accent = read("--accent", atlasInk.accent);
}
syncAtlasColors();


const closeZoom = 2.2;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function pointMatches(row, {stage, list, called, ids}) {
  return (!stage || row[1] === stage) && (!list || row[7].includes(list)) &&
    (called !== "called" || row[2]) && (called !== "uncalled" || !row[2]) && (!ids || ids.has(row[0]));
}

function compileAtlasShader(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source.join("\n"));
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw Error("Map shader unavailable.");
  return shader;
}

class AtlasPoints {
  constructor(canvas) {
    const gl = canvas.getContext("webgl", {alpha:true, antialias:false});
    if (!gl) throw Error("WebGL unavailable.");
    this.gl = gl;
    this.program = gl.createProgram();
    const vertex = compileAtlasShader(gl, gl.VERTEX_SHADER, [
      "attribute vec2 position;",
      "attribute vec3 color;",
      "attribute vec2 marker;",
      "uniform vec2 center, view;",
      "uniform float zoom, ratio;",
      "varying vec3 tint;",
      "varying float shape;",
      "void main(){",
      "  vec2 p = (position - center) * zoom / view;",
      "  gl_Position = vec4(p.x * 2.0, -p.y * 2.0, 0.0, 1.0);",
      "  gl_PointSize = marker.x * ratio;",
      "  tint = color; shape = marker.y;",
      "}",
    ]);
    const fragment = compileAtlasShader(gl, gl.FRAGMENT_SHADER, [
      "precision mediump float;",
      "varying vec3 tint;",
      "varying float shape;",
      "void main(){",
      "  vec2 p = gl_PointCoord * 2.0 - 1.0;",
      "  vec2 q = abs(p);",
      "  float d = length(p);",
      "  if (shape > 0.5 && shape < 1.5) d = max(q.x,q.y);",
      "  if (shape > 1.5 && shape < 2.5) d = q.x+q.y;",
      "  if (shape > 2.5 && shape < 3.5) d = max(p.y, q.x*1.65-p.y*0.72);",
      "  if (shape > 3.5 && shape < 4.5) d = max(q.y, q.x*0.87+q.y*0.5);",
      "  if (shape > 4.5 && shape < 5.5) d = pow(q.x,0.65)+pow(q.y,0.65);",
      "  if (shape > 5.5) d = min(max(q.x,q.y*2.6),max(q.x*2.6,q.y));",
      "  float opacity = (1.0-smoothstep(0.75,1.0,d)) * 0.88;",
      "  if(opacity < 0.02) discard;",
      "  gl_FragColor = vec4(tint,opacity);",
      "}",
    ]);
    gl.attachShader(this.program, vertex);
    gl.attachShader(this.program, fragment);
    gl.deleteShader(vertex);
    gl.deleteShader(fragment);
    gl.linkProgram(this.program);
    if (!gl.getProgramParameter(this.program, gl.LINK_STATUS)) throw Error("Map program unavailable.");
    gl.useProgram(this.program);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    this.buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    for (const [name, components, offset] of [["position",2,0],["color",3,8],["marker",2,20]]) {
      const location = gl.getAttribLocation(this.program, name);
      gl.enableVertexAttribArray(location);
      gl.vertexAttribPointer(location, components, gl.FLOAT, false, 28, offset);
    }
    this.uniforms = Object.fromEntries(["center","view","zoom","ratio"].map(name =>
      [name, gl.getUniformLocation(this.program, name)]));
    this.count = 0;
  }

  fill(data) {
    this.gl.bufferData(this.gl.ARRAY_BUFFER, data, this.gl.DYNAMIC_DRAW);
    this.count = data.length / 7;
  }

  destroy() {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, 0, gl.STATIC_DRAW);
    gl.deleteBuffer(this.buffer);
    gl.deleteProgram(this.program);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    this.gl = null;
    this.buffer = null;
    this.program = null;
  }

  draw(view, camera, ratio) {
    const {gl, uniforms} = this;
    gl.viewport(0,0,gl.drawingBufferWidth,gl.drawingBufferHeight);
    gl.clearColor(0,0,0,0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform2f(uniforms.center, camera.x, camera.y);
    gl.uniform2f(uniforms.view, view.width, view.height);
    gl.uniform1f(uniforms.zoom, camera.zoom);
    gl.uniform1f(uniforms.ratio, ratio);
    gl.drawArrays(gl.POINTS, 0, this.count);
  }
}

class ProspectAtlas {
  constructor(view, hit, stagePick, fallback) {
    this.view = view;
    this.ink = view.querySelector("#atlas-labels");
    this.field = view.querySelector("#atlas-field");
    this.fieldContext = this.field.getContext("2d");
    this.marks = view.querySelector("#atlas-points");
    this.layer = view.querySelector("#atlas-regions");
    this.camera = {x:0,y:0,zoom:1};
    this.width = this.height = 0;
    this.ratio = 1;
    this.motion = matchMedia("(prefers-reduced-motion: reduce)");
    this.version = 0;
    this.frame = 0;
    this.rows = [];
    this.index = new Map();
    this.stageIndex = new Map(atlasStages.map((s, i) => [s.id,i]));
    this.filter = {};
    this.selected = null;
    this.hit = hit;
    this.events = new AbortController();
    try {
      this.points = new AtlasPoints(this.marks);
    } catch {
      throw Error("WebGL is unavailable. Use the list for individual records.");
    }
    try {
      this.worker = new Worker("/atlas-layout.js");
    } catch {
      this.points.destroy();
      throw Error("Map layout unavailable. The list is ready.");
    }
    this.rgb = atlasStages.map(s => [1,3,5].map(i => parseInt(s.color.slice(i,i+2),16)/255));
    document.addEventListener("gd:theme", () => {
      syncAtlasColors();
      this.rgb = atlasStages.map(s => [1,3,5].map(i => parseInt(s.color.slice(i,i+2),16)/255));
      this.bufferMode = undefined;
      this.refresh();
    }, {signal: this.events.signal});
    this.buttons = atlasStages.map(stage => {
      const el = node("button", undefined, "atlas-region");
      el.type = "button";
      el.dataset.stage = stage.id;
      el.append(node("span", stage.shape, "region-shape"), node("span", stage.label), node("strong","—"));
      el.firstElementChild.setAttribute("aria-hidden","true");
      el.addEventListener("click", () => stagePick(stage.id));
      this.layer.append(el);
      return el;
    });
    this.ctx = this.ink.getContext("2d");
    view.dataset.renderer = "webgl";
    this.marks.addEventListener("webglcontextlost", event => {
      event.preventDefault();
      fallback("Graphics context lost. Use the list for individual records.");
    }, {signal:this.events.signal});
    this.worker.onmessage = event => this.accept(event.data);
    this.worker.onerror = () => fallback("Map layout unavailable. The list is ready.");
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(view);
    this.bind();
    this.resize();
  }

  destroy() {
    this.events.abort();
    if (this.drag && this.view.hasPointerCapture(this.drag.pointerId)) this.view.releasePointerCapture(this.drag.pointerId);
    this.observer.disconnect();
    this.worker.onmessage = null;
    this.worker.onerror = null;
    this.worker.terminate();
    this.points.destroy();
    cancelAnimationFrame(this.frame);
    this.rows = [];
    this.layout = null;
    this.visible = null;
    this.clusterCounts = null;
    this.index.clear();
    this.layer.replaceChildren();
    this.view.classList.remove("panning");
    for (const key of ["points","focused","renderer"]) delete this.view.dataset[key];
    for (const canvas of [this.field,this.ink,this.marks]) canvas.width = canvas.height = 1;
    if (typeof releaseOrbitTexture === "function") releaseOrbitTexture();
  }

  updateProspect(record, group, listNames) {
    const index = this.index.get(record.id);
    if (index === undefined) return;
    const row = this.rows[index];
    const moved = row[1] !== record.stage;
    const called = row[2] !== record.called;
    row[1] = record.stage;
    row[2] = record.called;
    if (moved) this.setRows(this.rows,group,listNames,record.id);
    else if (called && this.filter.called) this.setFilter(this.filter,true);
  }

  setRows(rows, group, listNames, moved = null) {
    const previous = moved && this.position(moved);
    if (this.rows !== rows) this.index = new Map(rows.map((row, i) => [row[0],i]));
    this.rows = rows;
    const points = new Float64Array(rows.length * 3);
    const labels = [];
    const labelIndex = new Map();
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const label = group === "niche" ? row[5] || "Unspecified niche" :
        group === "location" ? row[6] || "Unspecified location" : listNames[row[7][0]] || "No list";
      if (!labelIndex.has(label)) {
        labelIndex.set(label,labels.length);
        labels.push(label);
      }
      points[3*i] = row[0];
      points[3*i+1] = this.stageIndex.get(row[1]) ?? 0;
      points[3*i+2] = labelIndex.get(label);
    }
    this.worker.postMessage({version:++this.version, points, stages:atlasStages, labels}, [points.buffer]);
    this.transition = previous ? {id:moved, from:previous} : null;
  }

  accept(layout) {
    if (layout.version !== this.version) return;
    this.layout = layout;
    this.setFilter(this.filter,true);
    const transition = this.transition;
    if (transition && !this.motion.matches) {
      this.movement = {...transition, to:this.position(transition.id), start:performance.now()};
      if (this.selected === transition.id && this.movement.to) {
        this.fly({...this.movement.to, zoom:Math.min(2.85,this.camera.zoom)},780);
      }
    }
    this.transition = null;
    if (this.deferredFocus) {
      this.focus(this.deferredFocus);
      this.deferredFocus = null;
    }
    if (!performance.getEntriesByName("atlas-ready").length) performance.mark("atlas-ready");
    this.view.dataset.points = String(this.rows.length);
    this.refresh();
  }

  setFilter(filter, force = false) {
    const old = this.filter;
    if (!force && filter.stage === old.stage && filter.list === old.list && filter.called === old.called && filter.ids === old.ids) return;
    this.filter = filter;
    if (!this.layout || this.layout.version !== this.version) return;
    this.visible = [];
    this.clusterCounts = new Uint32Array(this.layout.clusters.length);
    for (const [index,row] of this.rows.entries()) {
      if (!pointMatches(row,filter)) continue;
      this.visible.push(index);
      this.clusterCounts[this.layout.parent[index]]++;
    }
    this.bufferMode = null;
    this.refresh();
  }

  setCounts(stages, selected, locked) {
    for (const [i, button] of this.buttons.entries()) {
      const stage = stages[i];
      if (!stage) continue;
      button.lastElementChild.textContent = stage.total.toLocaleString();
      button.setAttribute("aria-pressed", String(selected === stage.id));
      button.setAttribute("aria-label", stage.label + ", " + stage.total.toLocaleString() + " prospects");
      button.disabled = locked;
    }
  }

  position(id) {
    const index = this.index.get(id);
    if (index === undefined || !this.layout || this.layout.version !== this.version) return null;
    const {pointPositions} = this.layout;
    return {x:pointPositions[index*2],y:pointPositions[index*2+1],stage:this.stageIndex.get(this.rows[index][1]) ?? 0};
  }

  focus(id) {
    this.selected = id;
    const point = this.position(id);
    if (point) {
      this.view.removeAttribute("data-focused");
      this.focused = id;
      this.fly({...point, zoom:Math.max(this.camera.zoom, 3.6)});
    }
    else this.deferredFocus = id;
  }

  centerStage(id) {
    const stage = atlasStages.find(item => item.id === id);
    if (stage) this.fly({x:stage.x,y:stage.y+12,zoom:Math.max(this.fitZoom() * 2.7, 1.15)});
    else this.fit();
  }

  fitZoom() {
    return Math.min(this.width / 1510, this.height / 640);
  }

  fit() {
    if (this.width) this.fly({x:0,y:0,zoom:this.fitZoom()});
  }

  fly(target, duration = 470) {
    this.flight = this.motion.matches ? null : {from:{...this.camera},to:target,start:performance.now(),duration};
    if (!this.flight) this.camera = target;
    this.refresh();
  }

  zoom(factor, x = this.width/2, y = this.height/2) {
    const previous = this.camera.zoom;
    const target = clamp(previous * factor, this.fitZoom() * .7, 26);
    this.flight = null;
    this.camera.x += (x - this.width/2) * (1/previous - 1/target);
    this.camera.y += (y - this.height/2) * (1/previous - 1/target);
    this.camera.zoom = target;
    this.refresh();
  }

  resize() {
    const width = this.view.clientWidth, height = this.view.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(1.5, devicePixelRatio || 1, Math.sqrt(700_000 / (width * height)));
    if (width === this.width && height === this.height && ratio === this.ratio) return;
    const first = !this.width;
    const fitted = this.camera.x === 0 && this.camera.y === 0 && Math.abs(this.camera.zoom-this.fitZoom()) < .001;
    this.width = width;
    this.height = height;
    this.ratio = ratio;
    const pxW = Math.max(1, Math.round(width * this.ratio));
    const pxH = Math.max(1, Math.round(height * this.ratio));
    for (const canvas of [this.field,this.ink,this.marks]) {
      canvas.width = pxW;
      canvas.height = pxH;
    }
    if ((first && !this.selected) || fitted) this.camera.zoom = this.fitZoom();
    this.refresh();
  }

  refresh() {
    if (!this.frame && !document.hidden) this.frame = requestAnimationFrame(time => this.draw(time));
  }

  screen(x,y) {
    return [(x-this.camera.x)*this.camera.zoom + this.width/2,
            (y-this.camera.y)*this.camera.zoom + this.height/2];
  }

  bind() {
    const signal = this.events.signal;
    document.addEventListener("visibilitychange", () => this.refresh(), {signal});
    this.view.addEventListener("wheel", event => {
      if (event.target.closest("button") || !this.width) return;
      event.preventDefault();
      const box = this.view.getBoundingClientRect();
      this.zoom(Math.exp(-clamp(event.deltaY,-200,200)*.002),event.clientX-box.left,event.clientY-box.top);
    }, {passive:false,signal});
    this.view.addEventListener("pointerdown", event => {
      if (event.button !== 0 || event.target.closest("button")) return;
      this.flight = null;
      this.drag = {x:event.clientX,y:event.clientY,distance:0,pointerId:event.pointerId};
      this.view.setPointerCapture(event.pointerId);
    }, {signal});
    this.view.addEventListener("pointermove", event => {
      if (!this.drag) return;
      const dx = event.clientX-this.drag.x, dy = event.clientY-this.drag.y;
      this.drag.distance += Math.abs(dx)+Math.abs(dy);
      this.drag.x = event.clientX;
      this.drag.y = event.clientY;
      this.camera.x -= dx/this.camera.zoom;
      this.camera.y -= dy/this.camera.zoom;
      this.view.classList.toggle("panning",this.drag.distance > 4);
      this.refresh();
    }, {signal});
    this.view.addEventListener("pointerup", event => {
      if (this.drag && this.drag.distance <= 4) {
        const rect = this.view.getBoundingClientRect();
        this.pick(event.clientX-rect.left,event.clientY-rect.top);
      }
      this.drag = null;
      this.view.classList.remove("panning");
    }, {signal});
    this.view.addEventListener("lostpointercapture", () => {
      this.drag = null;
      this.view.classList.remove("panning");
    }, {signal});
    this.view.addEventListener("keydown", event => {
      if (event.target !== this.view) return;
      const shift = 85/this.camera.zoom;
      switch (event.key) {
        case "+": case "=": this.zoom(1.32); break;
        case "-": this.zoom(1/1.32); break;
        case "0": this.fit(); break;
        case "ArrowLeft": this.camera.x -= shift; break;
        case "ArrowRight": this.camera.x += shift; break;
        case "ArrowUp": this.camera.y -= shift; break;
        case "ArrowDown": this.camera.y += shift; break;
        default: return;
      }
      event.preventDefault();
      this.refresh();
    }, {signal});
  }

  pick(x,y) {
    if (!this.layout) return;
    let best, distance = this.camera.zoom < closeZoom || !this.points ? 25**2 : 14**2;
    const test = (px,py,id) => {
      const [sx,sy] = this.screen(px,py);
      const next = (sx-x)**2+(sy-y)**2;
      if (next < distance) { distance = next; best = id; }
    };
    if (this.camera.zoom < closeZoom || !this.points) {
      this.layout.clusters.forEach((cluster,i) => {
        if (this.clusterCounts?.[i]) test(cluster.x,cluster.y,i);
      });
      if (best !== undefined) {
        const c = this.layout.clusters[best];
        this.fly({x:c.x,y:c.y,zoom:Math.max(3.5,this.camera.zoom*1.5)});
      }
    } else {
      const positions = this.layout.pointPositions;
      for (const index of this.visible) test(positions[2*index],positions[2*index+1],index);
      if (best !== undefined) {
        this.selected = this.rows[best][0];
        this.hit(this.selected,this.view);
        this.refresh();
      }
    }
  }

  vertices(detail) {
    const length = detail ? this.visible.length : this.layout.clusters.length;
    const data = new Float32Array(length * 7);
    let cursor = 0;
    const add = (x,y,stage,size) => {
      const [r,g,b] = this.rgb[stage];
      data[cursor++] = x;
      data[cursor++] = y;
      data[cursor++] = r;
      data[cursor++] = g;
      data[cursor++] = b;
      data[cursor++] = size;
      data[cursor++] = stage;
    };
    if (detail) {
      for (const i of this.visible) {
        const stage = this.stageIndex.get(this.rows[i][1]) ?? 0;
        add(this.layout.pointPositions[i*2],this.layout.pointPositions[i*2+1],stage,7.2);
      }
    } else {
      this.layout.clusters.forEach((c,i) => {
        const sum = this.clusterCounts[i];
        if (sum) add(c.x,c.y,c.stage,clamp(12+Math.log2(sum+1)*1.6,13,28));
      });
    }
    return data.subarray(0,cursor);
  }

  draw(now) {
    this.frame = 0;
    if (!this.width || !this.ctx) return;
    if (this.flight) {
      const {from,to,start,duration} = this.flight;
      const t = clamp((now-start)/duration,0,1);
      const ease = 1-(1-t)**3;
      this.camera = {
        x:from.x+(to.x-from.x)*ease,y:from.y+(to.y-from.y)*ease,
        zoom:from.zoom+(to.zoom-from.zoom)*ease,
      };
      if (t === 1) this.flight = null;
      else this.refresh();
    }
    const ctx = this.ctx;
    ctx.setTransform(this.ratio,0,0,this.ratio,0,0);
    ctx.clearRect(0,0,this.width,this.height);
    ctx.lineWidth = 1;
    const detail = this.camera.zoom >= closeZoom && !!this.points;
    this.drawField(detail);
    if (!this.layout || this.layout.version !== this.version || !this.clusterCounts) return;
    if (this.points && detail !== this.bufferMode) {
      this.points.fill(this.vertices(detail));
      this.bufferMode = detail;
    }
    this.points?.draw(this,this.camera,this.ratio);
    ctx.font = "600 12px Inter, system-ui";
    if (!detail) this.drawClusters(ctx);
    else this.drawNames(ctx);
    const chosen = this.position(this.selected);
    if (chosen) this.drawRing(ctx,chosen.x,chosen.y,atlasInk.accent,11);
    if (this.focused && !this.flight) {
      this.view.dataset.focused = String(this.focused);
      this.focused = null;
    }
    if (this.movement?.to) {
      const {from,to,start} = this.movement;
      const t = clamp((now-start)/780,0,1);
      const x = from.x+(to.x-from.x)*t;
      const y = from.y+(to.y-from.y)*t - 210*t*(1-t);
      ctx.beginPath();
      ctx.moveTo(...this.screen(from.x,from.y));
      const midpoint = this.screen((from.x+to.x)/2,(from.y+to.y)/2-105);
      ctx.quadraticCurveTo(...midpoint,...this.screen(to.x,to.y));
      ctx.strokeStyle = atlasInk.accent + "ad";
      ctx.stroke();
      this.drawRing(ctx,x,y,atlasStages[to.stage].color,13);
      if (t === 1) this.movement = null;
      else this.refresh();
    }
  }

  drawField(detail) {
    const field = this.fieldContext;
    if (!field) return;
    field.setTransform(this.ratio,0,0,this.ratio,0,0);
    field.clearRect(0,0,this.width,this.height);
    const root = this.screen(0,0);
    const orbitSize = Math.min(238*this.camera.zoom,this.height*.42);
    if (!detail) {
      field.beginPath();
      field.arc(...root, Math.max(4, orbitSize * .04), 0, 2 * Math.PI);
      field.fillStyle = atlasInk.accent;
      field.fill();
    }
    for (const [i,stage] of atlasStages.entries()) {
      const point = this.screen(stage.x,stage.y);
      const label = this.screen(stage.x,stage.y-91);
      const button = this.buttons[i];
      button.style.transform = "translate(" + label[0] + "px," + label[1] + "px) translate(-50%,-50%)";
      const inView = label[0] >= 44 && label[0] <= this.width-44 && label[1] >= 15 && label[1] <= this.height-15;
      button.hidden = !inView;
      if (detail && this.filter.stage && this.filter.stage !== stage.id) continue;
      const selected = this.filter.stage === stage.id;
      const line = field.createLinearGradient(root[0],root[1],point[0],point[1]);
      line.addColorStop(0,atlasInk.accent + "18");
      line.addColorStop(.54,stage.color + (selected ? "aa" : "52"));
      line.addColorStop(1,stage.color + (selected ? "ee" : "82"));
      field.strokeStyle = line;
      field.lineWidth = selected ? 1.9 : 1.05;
      const center = (root[0]+point[0])/2;
      field.beginPath();
      field.moveTo(...root);
      field.bezierCurveTo(center,root[1],center,point[1],...point);
      field.stroke();
    }
  }

  drawRing(ctx,x,y,color,radius) {
    const [sx,sy] = this.screen(x,y);
    ctx.beginPath();
    ctx.arc(sx,sy,radius,0,2*Math.PI);
    ctx.strokeStyle = color;
    ctx.stroke();
  }

  drawClusters(ctx) {
    const used = new Set();
    ctx.textAlign = "center";
    this.layout.clusters.forEach((c,i) => {
      const sum = this.clusterCounts[i], [x,y] = this.screen(c.x,c.y);
      if (!sum || x < 0 || y < 0 || x > this.width || y > this.height) return;
      if (!this.points) {
        ctx.fillStyle = atlasStages[c.stage].color;
        ctx.beginPath();
        ctx.arc(x,y,6,0,2*Math.PI);
        ctx.fill();
      }
      const tile = Math.round(x/63) + ":" + Math.round(y/32);
      if (used.has(tile)) return;
      used.add(tile);
      const stage = atlasStages[c.stage];
      ctx.beginPath();
      ctx.moveTo(...this.screen(stage.x,stage.y));
      ctx.lineTo(x,y);
      ctx.strokeStyle = stage.color + "35";
      ctx.stroke();
      ctx.fillStyle = atlasInk.text;
      ctx.fillText(sum.toLocaleString(),x,y+23);
      if (this.camera.zoom > 1.12) {
        ctx.fillStyle = atlasInk.muted;
        ctx.fillText(c.label.slice(0,29),x,y+38);
      }
    });
  }

  drawNames(ctx) {
    const used = new Set();
    const positions = this.layout.pointPositions;
    ctx.textAlign = "left";
    const draw = (i, selected) => {
      const [x,y] = this.screen(positions[2*i],positions[2*i+1]);
      if (x < 8 || y < 12 || x > this.width-90 || y > this.height-12) return;
      const tile = Math.floor(x/125) + ":" + Math.floor(y/20);
      if (!selected && used.has(tile)) return;
      used.add(tile);
      ctx.strokeStyle = atlasInk.surface;
      ctx.lineWidth = 3;
      ctx.fillStyle = selected ? atlasInk.accent : atlasInk.text;
      const name = this.rows[i][8].slice(0,25);
      ctx.strokeText(name,x+7,y-5);
      ctx.fillText(name,x+7,y-5);
      ctx.lineWidth = 1;
    };
    const selected = this.index.get(this.selected);
    if (selected !== undefined && pointMatches(this.rows[selected],this.filter)) draw(selected,true);
    if (this.camera.zoom < 3.45) return;
    for (const i of this.visible) {
      if (i !== selected) draw(i,false);
      if (used.size >= 45) break;
    }
  }
}

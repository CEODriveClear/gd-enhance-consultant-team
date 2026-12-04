"use strict";

(() => {
  const radians = Math.PI / 180;
  const orbit = Math.PI * 2;
  const home = {lon: -97 * radians, lat: 37 * radians, scale: 1};
  const minScale = .62;
  const maxScale = 1.55;
  const maxCanvasPixels = 640_000;
  const idleFrameInterval = 1000 / 20;
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const shortest = angle => Math.atan2(Math.sin(angle), Math.cos(angle));
  let geography;

  function unitPoint(lon, lat) {
    const longitude = lon * radians;
    const latitude = lat * radians;
    const width = Math.cos(latitude);
    return [width * Math.sin(longitude), Math.sin(latitude), width * Math.cos(longitude)];
  }

  function vectors(coordinates) {
    const points = new Float32Array(coordinates.length * 1.5);
    for (let i = 0; i < coordinates.length; i += 2) {
      points.set(unitPoint(coordinates[i], coordinates[i + 1]), i * 1.5);
    }
    return points;
  }

  function coordinatesAlong(start, end, interval, constant, longitude) {
    const points = [];
    for (let value = start; value <= end; value += interval) {
      if (longitude) points.push(constant, value);
      else points.push(value, constant);
    }
    return vectors(points);
  }

  const graticule = [];
  for (let lon = -180; lon < 180; lon += 30) graticule.push(coordinatesAlong(-90, 90, 3, lon, true));
  for (let lat = -60; lat <= 60; lat += 30) graticule.push(coordinatesAlong(-180, 180, 3, lat, false));

  function loadGeography() {
    geography ??= fetch("/mission-globe-land.json").then(response => {
      if (!response.ok) throw Error("Globe geography couldn't load.");
      return response.json();
    }).then(data => ({
      coast: data.coast.map(vectors),
      boundaries: data.boundaries.map(vectors),
      points: vectors(data.points),
    })).catch(error => {
      geography = undefined;
      throw error;
    });
    return geography;
  }

  // Globe colors for each color mode. The page's light/dark toggle swaps these.
  const PALETTES = {
    light: {
      glow: ["rgba(37,99,235,.55)", "rgba(37,99,235,.3)", "rgba(37,99,235,.08)", "rgba(37,99,235,0)"],
      halo: ["rgba(37,99,235,0)", "rgba(37,99,235,.10)", "rgba(37,99,235,.03)", "rgba(37,99,235,0)"],
      ocean: ["#ffffff", "#f4f6fa", "#e9edf4", "#dfe5ee"],
      rim: ["rgba(37,99,235,.55)", "rgba(37,99,235,.35)", "rgba(37,99,235,.3)", "rgba(37,99,235,.5)"],
      land: ["rgba(82,82,91,.42)", "rgba(82,82,91,.36)", "rgba(82,82,91,.3)"],
      graticule: "rgba(24,24,27,.07)", boundaries: "rgba(82,82,91,.18)", coast: "rgba(82,82,91,.45)",
      dot: "#2563eb", highlight: "#1d4ed8", ring: "#2563eb",
    },
    dark: {
      glow: ["rgba(96,165,250,.7)", "rgba(96,165,250,.38)", "rgba(96,165,250,.1)", "rgba(96,165,250,0)"],
      halo: ["rgba(96,165,250,0)", "rgba(96,165,250,.12)", "rgba(96,165,250,.04)", "rgba(96,165,250,0)"],
      ocean: ["#2a2a30", "#202024", "#1a1a1e", "#151518"],
      rim: ["rgba(147,197,253,.7)", "rgba(96,165,250,.5)", "rgba(96,165,250,.4)", "rgba(147,197,253,.6)"],
      land: ["rgba(212,212,216,.5)", "rgba(161,161,170,.42)", "rgba(161,161,170,.32)"],
      graticule: "rgba(255,255,255,.06)", boundaries: "rgba(161,161,170,.2)", coast: "rgba(212,212,216,.45)",
      dot: "#60a5fa", highlight: "#bfdbfe", ring: "#93c5fd",
    },
  };
  let colors = PALETTES[document.documentElement.dataset.theme === "dark" ? "dark" : "light"];

  function pointGlow() {
    const sprite = document.createElement("canvas");
    sprite.width = sprite.height = 48;
    const context = sprite.getContext("2d");
    const gradient = context.createRadialGradient(24, 24, 1, 24, 24, 24);
    [0, .27, .62, 1].forEach((stop, i) => gradient.addColorStop(stop, colors.glow[i]));
    context.fillStyle = gradient;
    context.fillRect(0, 0, 48, 48);
    return sprite;
  }

  function mount(canvas, options = {}) {
    const context = canvas.getContext("2d", {alpha: true});
    if (!context) throw Error("This browser couldn't start the globe.");
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    const listeners = new AbortController();
    const backdrop = document.createElement("canvas");
    const backdropContext = backdrop.getContext("2d");
    const camera = {...home};
    const target = {...home};
    const pointers = new Map();
    let land;
    let sprite;
    let cities = [];
    let hits = [];
    let visibleDots = [];
    let width = 0;
    let height = 0;
    let ratio = 1;
    let frame = 0;
    let timer = 0;
    let last = 0;
    let active = false;
    let visible = true;
    let spinning = false;
    let spinAfter = 0;
    let drag;
    let pinchDistance;
    let offset = {lon: 0, lat: 0};
    let hovered;
    let selected;
    let cachedBackdrop;
    let cachedProjection;
    const projectedPoint = [0, 0, 0];
    const glowTiles = new Set();
    const dotTiles = new Set();

    function listen(element, event, handler) {
      element.addEventListener(event, handler, {signal: listeners.signal});
    }

    function canPaint() {
      return active && visible && !document.hidden;
    }

    function pauseFrames() {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      frame = timer = last = 0;
    }

    function schedule(delay = 0) {
      if (frame || !canPaint()) return;
      if (delay > 0) {
        if (!timer) timer = setTimeout(() => {
          timer = 0;
          schedule();
        }, delay);
      } else {
        clearTimeout(timer);
        timer = 0;
        frame = requestAnimationFrame(paint);
      }
    }

    document.addEventListener("gd:theme", event => {
      colors = PALETTES[event.detail === "dark" ? "dark" : "light"];
      sprite = undefined;
      cachedBackdrop = undefined;
      schedule();
    });

    function setSpinning(value) {
      spinning = value;
      spinAfter = value ? performance.now() : 0;
      options.onSpin?.(spinning);
      schedule();
      return spinning;
    }

    function resize() {
      const nextWidth = canvas.clientWidth, nextHeight = canvas.clientHeight;
      if (width !== nextWidth || height !== nextHeight) {
        cachedBackdrop = cachedProjection = undefined;
      }
      width = nextWidth;
      height = nextHeight;
      if (!active || !width || !height) return;
      ratio = Math.min(devicePixelRatio || 1, 1.5, Math.sqrt(maxCanvasPixels / (width * height)));
      const pixelsWide = Math.max(1, Math.round(width * ratio));
      const pixelsTall = Math.max(1, Math.round(height * ratio));
      if (canvas.width !== pixelsWide || canvas.height !== pixelsTall) {
        canvas.width = pixelsWide;
        canvas.height = pixelsTall;
        cachedBackdrop = undefined;
        cachedProjection = undefined;
      }
      schedule();
    }

    const sizeWatcher = new ResizeObserver(resize);
    sizeWatcher.observe(canvas);
    const visibilityWatcher = new IntersectionObserver(entries => {
      visible = entries[0].isIntersecting;
      if (visible) schedule();
      else pauseFrames();
    });
    visibilityWatcher.observe(canvas);

    function setActive(value) {
      if (active === value) return;
      active = value;
      if (active) {
        resize();
        if (!land) loadGeography().then(result => {
          land = result;
          schedule();
        }).catch(error => options.onError?.(error));
      } else {
        pauseFrames();
        canvas.width = canvas.height = 1;
        backdrop.width = backdrop.height = 1;
        if (sprite) {
          sprite.width = sprite.height = 1;
          sprite = undefined;
        }
        land = undefined;
        geography = undefined;
        cities = [];
        cachedBackdrop = cachedProjection = undefined;
        hits = [];
        visibleDots = [];
        glowTiles.clear();
        dotTiles.clear();
        clearHover();
      }
    }

    function setData(data) {
      const valid = (data?.cities || []).filter(city =>
        Number.isFinite(city.lon) && Number.isFinite(city.lat) && city.total > 0
      );
      const dense = valid.length > 600;
      cities = valid.map(city => ({
        city,
        position: unitPoint(city.lon, city.lat),
        phase: city.lat * .23 + city.lon * .16,
        size: dense
          ? Math.min(3.5, .7 + Math.log2(city.total + 1) * .22)
          : Math.min(3.7, 1.25 + Math.log2(city.total) * .43),
      }));
      cities.sort((a, b) => a.city.total - b.city.total);
      cachedProjection = undefined;
      schedule();
    }

    function delta(now) {
      const elapsed = last ? Math.min((now - last) / 1000, .075) : 0;
      last = now;
      return elapsed;
    }

    function followCamera(elapsed, now) {
      if (!drag && !pointers.size) {
        if (spinning && now >= spinAfter) target.lon += elapsed * .057;
        target.lon += offset.lon * elapsed;
        target.lat = clamp(target.lat + offset.lat * elapsed, -1.48, 1.48);
        const damping = Math.exp(-8 * elapsed);
        offset.lon *= damping;
        offset.lat *= damping;
      }
      const ease = motion.matches || drag || pointers.size ? 1 : 1 - Math.exp(-12 * Math.max(elapsed, .016));
      camera.lon += shortest(target.lon - camera.lon) * ease;
      camera.lat += (target.lat - camera.lat) * ease;
      camera.scale += (target.scale - camera.scale) * ease;
      const moving = Math.abs(shortest(target.lon - camera.lon)) + Math.abs(target.lat - camera.lat) + Math.abs(target.scale - camera.scale) > .0001;
      if (Math.abs(offset.lon) + Math.abs(offset.lat) > .003) return true;
      offset.lon = offset.lat = 0;
      if (!moving) Object.assign(camera, target);
      return moving;
    }

    function drawSphere(x, y, radius) {
      const halo = context.createRadialGradient(x, y, radius * .94, x, y, radius * 1.18);
      [0, .25, .59, 1].forEach((stop, i) => halo.addColorStop(stop, colors.halo[i]));
      context.fillStyle = halo;
      context.fillRect(x - radius * 1.18, y - radius * 1.18, radius * 2.36, radius * 2.36);

      const ocean = context.createRadialGradient(x - radius * .42, y - radius * .42, radius * .03,
        x + radius * .11, y + radius * .11, radius * 1.19);
      [0, .48, .87, 1].forEach((stop, i) => ocean.addColorStop(stop, colors.ocean[i]));
      context.fillStyle = ocean;
      context.beginPath();
      context.arc(x, y, radius, 0, orbit);
      context.fill();
    }

    function drawRim(x, y, radius) {
      const atmosphere = context.createLinearGradient(x - radius * .82, y - radius * .74, x + radius * .78, y + radius * .75);
      [0, .36, .72, 1].forEach((stop, i) => atmosphere.addColorStop(stop, colors.rim[i]));
      context.strokeStyle = atmosphere;
      context.lineWidth = 1.35;
      context.beginPath();
      context.arc(x, y, radius, 0, orbit);
      context.stroke();
    }

    function drawLines(lines, transform, x, y, radius, color, weight) {
      context.strokeStyle = color;
      context.lineWidth = weight;
      context.beginPath();
      for (const line of lines) {
        let previousX = 0, previousY = 0, previousDepth = 0;
        for (let i = 0; i < line.length; i += 3) {
          const [pointX, pointY, depth] = transform(line, i);
          const currentX = x + pointX * radius;
          const currentY = y - pointY * radius;
          if (i > 0) {
            if (depth >= 0 && previousDepth >= 0) {
              context.lineTo(currentX, currentY);
            } else if ((depth >= 0) !== (previousDepth >= 0)) {
              const fraction = previousDepth / (previousDepth - depth);
              const edgeX = previousX + (currentX - previousX) * fraction;
              const edgeY = previousY + (currentY - previousY) * fraction;
              if (depth >= 0) {
                context.moveTo(edgeX, edgeY);
                context.lineTo(currentX, currentY);
              } else context.lineTo(edgeX, edgeY);
            }
          } else if (depth >= 0) context.moveTo(currentX, currentY);
          previousX = currentX;
          previousY = currentY;
          previousDepth = depth;
        }
      }
      context.stroke();
    }

    function drawTexture(transform, x, y, radius) {
      const size = clamp(radius / 190, .7, 1.6);
      const light = context.createLinearGradient(x - radius, y - radius, x + radius, y + radius);
      [0, .53, 1].forEach((stop, i) => light.addColorStop(stop, colors.land[i]));
      context.fillStyle = light;
      context.beginPath();
      for (let i = 0; i < land.points.length; i += 3) {
        const [pointX, pointY, depth] = transform(land.points, i);
        if (depth < .055) continue;
        const thickness = size * (.41 + depth * .59);
        context.rect(x + pointX * radius - thickness / 2, y - pointY * radius - thickness / 2, thickness, thickness);
      }
      context.fill();
    }

    function projectCities(transform, x, y, radius) {
      if (cachedProjection?.lon === camera.lon && cachedProjection?.lat === camera.lat &&
          cachedProjection?.radius === radius) return;
      hits.length = 0;
      visibleDots.length = 0;
      for (const entry of cities) {
        const [pointX, pointY, depth] = transform(entry.position);
        if (depth < .043) continue;
        const px = x + pointX * radius;
        const py = y - pointY * radius;
        if (px < -10 || px > width + 10 || py < -10 || py > height + 10) continue;
        entry.x = px;
        entry.y = py;
        entry.dot = entry.size * (.62 + .38 * depth);
        hits.push(entry);
      }
      // Nearby markers share the brightest halo, and sub-pixel duplicates collapse until zoomed in.
      glowTiles.clear();
      dotTiles.clear();
      const tileWidth = 7;
      const columns = Math.ceil((width + 24) / tileWidth);
      const dotTileWidth = hits.length > 1200 ? 2 : 0;
      const dotColumns = dotTileWidth ? Math.ceil((width + 24) / dotTileWidth) : 0;
      for (let i = hits.length - 1; i >= 0; i--) {
        const entry = hits[i];
        const tile = Math.floor((entry.x + 12) / tileWidth) + columns * Math.floor((entry.y + 12) / tileWidth);
        entry.glows = !glowTiles.has(tile);
        glowTiles.add(tile);
        if (dotTileWidth) {
          const dTile = Math.floor((entry.x + 12) / dotTileWidth) + dotColumns * Math.floor((entry.y + 12) / dotTileWidth);
          if (!entry.glows && dotTiles.has(dTile)) continue;
          dotTiles.add(dTile);
        }
        visibleDots.push(entry);
      }
      visibleDots.reverse();
      cachedProjection = {lon: camera.lon, lat: camera.lat, radius};
    }

    function sameCity(a, b) {
      return Boolean(a && b && a.city === b.city && a.region === b.region);
    }

    function drawHighlight(entry, phase) {
      const {x: px, y: py, dot, phase: offsetPhase} = entry;
      const pulse = motion.matches ? .55 : (Math.sin(phase + offsetPhase) + 1) / 2;
      const glow = dot * (2.65 + pulse * 1.1);
      context.globalAlpha = .28 + pulse * .28;
      context.drawImage(sprite, px - glow, py - glow, glow * 2, glow * 2);
      context.globalAlpha = 1;
      context.beginPath();
      context.fillStyle = colors.highlight;
      context.arc(px, py, dot * 1.27, 0, orbit);
      context.fill();
      context.beginPath();
      context.strokeStyle = colors.ring;
      context.lineWidth = 1;
      context.arc(px, py, dot * 2 + 3, 0, orbit);
      context.stroke();
    }

    function drawCities(now) {
      if (!visibleDots.length) return;
      sprite ||= pointGlow();
      const phase = now * .00145;
      // Batch ambient non-glowing dots so tens of thousands of cities render smoothly.
      context.globalAlpha = .58;
      context.fillStyle = colors.dot;
      context.beginPath();
      for (let i = 0; i < visibleDots.length; i++) {
        const entry = visibleDots[i];
        if (entry.glows || sameCity(entry.city, selected) || sameCity(entry.city, hovered)) continue;
        const r = entry.dot;
        context.rect(entry.x - r, entry.y - r, r * 2, r * 2);
      }
      context.fill();

      // Draw glowing hub beacons with pulsing halos.
      let selectedEntry = null;
      let hoveredEntry = null;
      for (let i = 0; i < visibleDots.length; i++) {
        const entry = visibleDots[i];
        if (sameCity(entry.city, selected)) { selectedEntry = entry; continue; }
        if (sameCity(entry.city, hovered)) { hoveredEntry = entry; continue; }
        if (!entry.glows) continue;
        const {x: px, y: py, dot, phase: offsetPhase} = entry;
        const pulse = motion.matches ? .55 : (Math.sin(phase + offsetPhase) + 1) / 2;
        const glow = dot * (2.65 + pulse * 1.1);
        context.globalAlpha = .28 + pulse * .28;
        context.drawImage(sprite, px - glow, py - glow, glow * 2, glow * 2);
        context.globalAlpha = .48 + pulse * .24;
        context.beginPath();
        context.fillStyle = colors.dot;
        context.arc(px, py, dot, 0, orbit);
        context.fill();
      }
      if (selected && !selectedEntry) {
        selectedEntry = hits.find(entry => sameCity(entry.city, selected)) || null;
      }
      if (hovered && !hoveredEntry) {
        hoveredEntry = hits.find(entry => sameCity(entry.city, hovered)) || null;
      }
      if (selectedEntry) drawHighlight(selectedEntry, phase);
      if (hoveredEntry && hoveredEntry !== selectedEntry) drawHighlight(hoveredEntry, phase);
      context.globalAlpha = 1;
    }

    function drawBackdrop(transform, x, y, radius, stationary) {
      if (stationary && cachedBackdrop?.lon === camera.lon && cachedBackdrop?.lat === camera.lat &&
          cachedBackdrop?.radius === radius && cachedBackdrop?.land === land) {
        context.drawImage(backdrop, 0, 0, width, height);
        return;
      }
      drawSphere(x, y, radius);
      drawLines(graticule, transform, x, y, radius, colors.graticule, .6);
      if (land) {
        drawTexture(transform, x, y, radius);
        drawLines(land.boundaries, transform, x, y, radius, colors.boundaries, .62);
        drawLines(land.coast, transform, x, y, radius, colors.coast, .8);
      }
      drawRim(x, y, radius);
      if (stationary && backdropContext) {
        backdrop.width = canvas.width;
        backdrop.height = canvas.height;
        backdropContext.drawImage(canvas, 0, 0);
        cachedBackdrop = {lon: camera.lon, lat: camera.lat, radius, land};
      } else if (backdrop.width > 1 || backdrop.height > 1) {
        backdrop.width = backdrop.height = 1;
        cachedBackdrop = undefined;
      }
    }

    function paint(now) {
      frame = 0;
      if (!(active && visible && width && height) || document.hidden) return;
      const moving = followCamera(delta(now), now);
      const rotating = spinning && now >= spinAfter;
      const radius = Math.min(width * .54, height * .61) * camera.scale;
      const x = width * .5;
      const y = height * .64;
      const cosLon = Math.cos(camera.lon), sinLon = Math.sin(camera.lon);
      const cosLat = Math.cos(camera.lat), sinLat = Math.sin(camera.lat);
      const transform = (point, index = 0) => {
        const px = point[index], py = point[index + 1], pz = point[index + 2];
        const depth = px * sinLon + pz * cosLon;
        projectedPoint[0] = px * cosLon - pz * sinLon;
        projectedPoint[1] = py * cosLat - depth * sinLat;
        projectedPoint[2] = py * sinLat + depth * cosLat;
        return projectedPoint;
      };
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      drawBackdrop(transform, x, y, radius, !moving && !drag && (!spinning || now < spinAfter));
      projectCities(transform, x, y, radius);
      drawCities(now);
      if (moving && !rotating && !drag) schedule();
      else if (rotating) {
        schedule(Math.max(1, idleFrameInterval - (performance.now() - now) - 8));
      } else if (spinning) schedule(Math.max(1, spinAfter - performance.now()));
    }

    function hitAt(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      let closest = null;
      let distance = 13 * 13;
      for (const hit of visibleDots) {
        const next = (clientX - rect.left - hit.x) ** 2 + (clientY - rect.top - hit.y) ** 2;
        if (next < distance) {
          closest = hit.city;
          distance = next;
        }
      }
      return closest;
    }

    function clearHover() {
      hovered = undefined;
      delete canvas.dataset.hover;
      options.onHover?.(null);
      schedule();
    }

    function select(city) {
      selected = city;
      setSpinning(false);
      options.onSelect?.(city);
    }

    function zoom(step) {
      target.scale = clamp(target.scale * 1.1 ** step, minScale, maxScale);
      schedule();
    }

    function focus(lon, lat) {
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
      target.lon = lon * radians;
      target.lat = clamp(lat * radians, -1.48, 1.48);
      target.scale = Math.max(target.scale, 1.1);
      selected = cities.find(({city}) => city.lon === lon && city.lat === lat)?.city;
      offset = {lon: 0, lat: 0};
      setSpinning(false);
    }

    function reset() {
      Object.assign(target, home);
      offset = {lon: 0, lat: 0};
      selected = undefined;
      setSpinning(false);
      options.onSelect?.(null);
    }

    function distanceBetweenPointers() {
      const [first, second] = pointers.values();
      return Math.hypot(first.x - second.x, first.y - second.y);
    }

    listen(canvas, "pointerdown", event => {
      if (event.button !== 0) return;
      pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
      canvas.setPointerCapture(event.pointerId);
      if (pointers.size === 1) {
        drag = {x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY, time: event.timeStamp, moved: false};
        offset = {lon: 0, lat: 0};
      } else if (pointers.size === 2) {
        pinchDistance = distanceBetweenPointers();
        drag.moved = true;
        setSpinning(false);
      }
    });

    listen(canvas, "pointermove", event => {
      if (!pointers.has(event.pointerId)) {
        hovered = hitAt(event.clientX, event.clientY);
        if (hovered) canvas.dataset.hover = "city";
        else delete canvas.dataset.hover;
        options.onHover?.(hovered, event);
        schedule();
        return;
      }
      pointers.set(event.pointerId, {x: event.clientX, y: event.clientY});
      if (pointers.size === 2) {
        const current = distanceBetweenPointers();
        if (pinchDistance > 0) target.scale = clamp(target.scale * current / pinchDistance, minScale, maxScale);
        pinchDistance = current;
        schedule();
        return;
      }
      if (pointers.size !== 1 || !drag) return;
      if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 4) return;
      if (!drag.moved) {
        drag.moved = true;
        canvas.dataset.dragging = "true";
        setSpinning(false);
        clearHover();
      }
      const sensitivity = .007 / Math.max(target.scale, .9);
      const lon = (drag.x - event.clientX) * sensitivity;
      const lat = (event.clientY - drag.y) * sensitivity;
      const seconds = Math.max(.012, (event.timeStamp - drag.time) / 1000);
      target.lon += lon;
      target.lat = clamp(target.lat + lat, -1.48, 1.48);
      if (!motion.matches) offset = {lon: clamp(lon / seconds, -1.5, 1.5), lat: clamp(lat / seconds, -1.5, 1.5)};
      Object.assign(drag, {x: event.clientX, y: event.clientY, time: event.timeStamp});
      schedule();
    });

    function release(event) {
      if (!pointers.delete(event.pointerId)) return;
      if (pointers.size) {
        const remaining = pointers.values().next().value;
        drag = {...remaining, startX: remaining.x, startY: remaining.y, time: event.timeStamp, moved: true};
        pinchDistance = undefined;
        return;
      }
      if (event.type === "pointerup" && drag && !drag.moved) {
        const city = hitAt(event.clientX, event.clientY);
        if (city) select(city);
      }
      if (!drag || event.timeStamp - drag.time > 70) offset = {lon: 0, lat: 0};
      delete canvas.dataset.dragging;
      drag = undefined;
      schedule();
    }

    listen(canvas, "pointerup", release);
    listen(canvas, "pointercancel", release);
    listen(canvas, "lostpointercapture", release);
    listen(canvas, "pointerleave", clearHover);
    listen(canvas, "keydown", event => {
      const rotation = {ArrowLeft: [-.13, 0], ArrowRight: [.13, 0], ArrowUp: [0, .13], ArrowDown: [0, -.13]}[event.key];
      if (rotation) {
        target.lon += rotation[0];
        target.lat = clamp(target.lat + rotation[1], -1.48, 1.48);
        setSpinning(false);
      } else if (event.key === "+" || event.key === "=") zoom(1);
      else if (event.key === "-") zoom(-1);
      else if (event.key === "Home" || event.key === "0") reset();
      else return;
      event.preventDefault();
    });
    canvas.addEventListener("wheel", event => {
      if (document.activeElement !== canvas || event.ctrlKey) return;
      event.preventDefault();
      zoom(event.deltaY < 0 ? 1 : -1);
    }, {signal: listeners.signal, passive: false});
    listen(motion, "change", () => {
      if (motion.matches) setSpinning(false);
      else schedule();
    });
    listen(document, "visibilitychange", () => {
      if (document.hidden) pauseFrames();
      else schedule();
    });
    options.onSpin?.(spinning);

    return {setData, setActive, reset, zoom, focus, toggleSpin: () => setSpinning(!spinning), destroy() {
      setActive(false);
      listeners.abort();
      sizeWatcher.disconnect();
      visibilityWatcher.disconnect();
    }};
  }

  window.GDMissionGlobe = {mount};
})();

"use strict";

(() => {
  const radians = Math.PI / 180;
  const orbit = Math.PI * 2;
  const home = {lon: -97 * radians, lat: 37 * radians, scale: 1};
  const minScale = .62;
  const maxScale = 1.55;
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
    const points = [];
    for (let i = 0; i < coordinates.length; i += 2) {
      points.push(unitPoint(coordinates[i], coordinates[i + 1]));
    }
    return points;
  }

  function coordinatesAlong(start, end, interval, constant, longitude) {
    const points = [];
    for (let value = start; value <= end; value += interval) {
      points.push(longitude ? unitPoint(constant, value) : unitPoint(value, constant));
    }
    return points;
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

  function pointGlow() {
    const sprite = document.createElement("canvas");
    sprite.width = sprite.height = 48;
    const context = sprite.getContext("2d");
    const gradient = context.createRadialGradient(24, 24, 1, 24, 24, 24);
    gradient.addColorStop(0, "rgba(156,234,220,.76)");
    gradient.addColorStop(.27, "rgba(105,205,194,.43)");
    gradient.addColorStop(.62, "rgba(67,171,169,.1)");
    gradient.addColorStop(1, "rgba(67,171,169,0)");
    context.fillStyle = gradient;
    context.fillRect(0, 0, 48, 48);
    return sprite;
  }

  function mount(canvas, options = {}) {
    const context = canvas.getContext("2d", {alpha: true});
    if (!context) throw Error("This browser couldn't start the globe.");
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    const listeners = new AbortController();
    const sprite = pointGlow();
    const backdrop = document.createElement("canvas");
    const backdropContext = backdrop.getContext("2d");
    const camera = {...home};
    const target = {...home};
    const pointers = new Map();
    let land;
    let cities = [];
    let hits = [];
    let width = 0;
    let height = 0;
    let ratio = 1;
    let frame = 0;
    let last = 0;
    let active = false;
    let visible = true;
    let spinning = !motion.matches;
    let spinAfter = performance.now() + 2800;
    let drag;
    let pinchDistance;
    let offset = {lon: 0, lat: 0};
    let hovered;
    let selected;
    let cachedBackdrop;

    function listen(element, event, handler) {
      element.addEventListener(event, handler, {signal: listeners.signal});
    }

    function schedule() {
      if (!frame && active && visible && !document.hidden) frame = requestAnimationFrame(paint);
    }

    function setSpinning(value) {
      spinning = value;
      spinAfter = value ? performance.now() : 0;
      options.onSpin?.(spinning);
      schedule();
      return spinning;
    }

    function resize() {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      ratio = Math.min(devicePixelRatio || 1, 2);
      const pixelsWide = Math.max(1, Math.round(width * ratio));
      const pixelsTall = Math.max(1, Math.round(height * ratio));
      if (canvas.width !== pixelsWide || canvas.height !== pixelsTall) {
        canvas.width = pixelsWide;
        canvas.height = pixelsTall;
        cachedBackdrop = undefined;
      }
      schedule();
    }

    const sizeWatcher = new ResizeObserver(resize);
    sizeWatcher.observe(canvas);
    const visibilityWatcher = new IntersectionObserver(entries => {
      visible = entries[0].isIntersecting;
      if (visible) schedule();
    });
    visibilityWatcher.observe(canvas);

    function setActive(value) {
      active = value;
      last = 0;
      if (active) {
        resize();
        if (!land) loadGeography().then(result => {
          land = result;
          schedule();
        }).catch(error => options.onError?.(error));
      } else {
        cancelAnimationFrame(frame);
        frame = 0;
        clearHover();
      }
    }

    function setData(data) {
      cities = (data?.cities || []).filter(city =>
        Number.isFinite(city.lon) && Number.isFinite(city.lat) && city.total > 0
      ).map(city => ({city, position: unitPoint(city.lon, city.lat)}));
      cities.sort((a, b) => a.city.total - b.city.total);
      schedule();
    }

    function delta(now) {
      const elapsed = last ? Math.min((now - last) / 1000, .035) : 0;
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
      halo.addColorStop(0, "rgba(142,112,254,0)");
      halo.addColorStop(.25, "rgba(139,112,255,.29)");
      halo.addColorStop(.59, "rgba(102,86,241,.095)");
      halo.addColorStop(1, "rgba(85,70,220,0)");
      context.fillStyle = halo;
      context.fillRect(x - radius * 1.18, y - radius * 1.18, radius * 2.36, radius * 2.36);

      const ocean = context.createRadialGradient(x - radius * .42, y - radius * .42, radius * .03,
        x + radius * .11, y + radius * .11, radius * 1.19);
      ocean.addColorStop(0, "#282952");
      ocean.addColorStop(.48, "#161c3f");
      ocean.addColorStop(.87, "#10132c");
      ocean.addColorStop(1, "#0a0d25");
      context.fillStyle = ocean;
      context.beginPath();
      context.arc(x, y, radius, 0, orbit);
      context.fill();
    }

    function drawRim(x, y, radius) {
      const atmosphere = context.createLinearGradient(x - radius * .82, y - radius * .74, x + radius * .78, y + radius * .75);
      atmosphere.addColorStop(0, "rgba(205,191,255,.97)");
      atmosphere.addColorStop(.36, "rgba(145,134,255,.84)");
      atmosphere.addColorStop(.72, "rgba(95,112,236,.6)");
      atmosphere.addColorStop(1, "rgba(152,101,251,.78)");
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
        let previous;
        for (const point of line) {
          const current = transform(point);
          const currentX = x + current[0] * radius;
          const currentY = y - current[1] * radius;
          if (previous) {
            if (current[2] >= 0 && previous[2] >= 0) {
              context.lineTo(currentX, currentY);
            } else if ((current[2] >= 0) !== (previous[2] >= 0)) {
              const fraction = previous[2] / (previous[2] - current[2]);
              const edgeX = x + (previous[0] + (current[0] - previous[0]) * fraction) * radius;
              const edgeY = y - (previous[1] + (current[1] - previous[1]) * fraction) * radius;
              if (current[2] >= 0) {
                context.moveTo(edgeX, edgeY);
                context.lineTo(currentX, currentY);
              } else context.lineTo(edgeX, edgeY);
            }
          } else if (current[2] >= 0) context.moveTo(currentX, currentY);
          previous = current;
        }
      }
      context.stroke();
    }

    function drawTexture(transform, x, y, radius) {
      const size = clamp(radius / 190, .7, 1.6);
      const light = context.createLinearGradient(x - radius, y - radius, x + radius, y + radius);
      light.addColorStop(0, "rgba(188,180,247,.74)");
      light.addColorStop(.53, "rgba(149,151,221,.58)");
      light.addColorStop(1, "rgba(106,123,198,.39)");
      context.fillStyle = light;
      context.beginPath();
      for (const point of land.points) {
        const current = transform(point);
        if (current[2] < .055) continue;
        const thickness = size * (.41 + current[2] * .59);
        context.rect(x + current[0] * radius - thickness / 2, y - current[1] * radius - thickness / 2, thickness, thickness);
      }
      context.fill();
    }

    function drawCities(now, transform, x, y, radius) {
      hits = [];
      for (const {city, position} of cities) {
        const current = transform(position);
        if (current[2] < .043) continue;
        const px = x + current[0] * radius;
        const py = y - current[1] * radius;
        if (px < -10 || px > width + 10 || py < -10 || py > height + 10) continue;
        const chosen = selected && city.city === selected.city && city.region === selected.region;
        const over = hovered && city.city === hovered.city && city.region === hovered.region;
        const pulse = motion.matches ? .55 : (Math.sin(now * .00145 + city.lat * .23 + city.lon * .16) + 1) / 2;
        const dot = Math.min(3.7, 1.25 + Math.log2(city.total) * .43) * (.62 + .38 * current[2]);
        const glow = dot * (2.65 + pulse * 1.1);
        context.globalAlpha = .28 + pulse * .28;
        context.drawImage(sprite, px - glow, py - glow, glow * 2, glow * 2);
        context.globalAlpha = chosen || over ? 1 : .48 + pulse * .24;
        context.beginPath();
        context.fillStyle = chosen || over ? "#c2fff4" : "#86dace";
        context.arc(px, py, dot * (chosen || over ? 1.27 : 1), 0, orbit);
        context.fill();
        if (chosen || over) {
          context.beginPath();
          context.strokeStyle = "#9cecdf";
          context.lineWidth = 1;
          context.arc(px, py, dot * 2 + 3, 0, orbit);
          context.stroke();
        }
        hits.push({city, x: px, y: py});
      }
      context.globalAlpha = 1;
    }

    function drawBackdrop(transform, x, y, radius, stationary) {
      if (stationary && cachedBackdrop?.lon === camera.lon && cachedBackdrop?.lat === camera.lat &&
          cachedBackdrop?.radius === radius && cachedBackdrop?.land === land) {
        context.drawImage(backdrop, 0, 0, width, height);
        return;
      }
      drawSphere(x, y, radius);
      context.save();
      context.beginPath();
      context.arc(x, y, radius, 0, orbit);
      context.clip();
      drawLines(graticule, transform, x, y, radius, "rgba(135,181,230,.19)", .6);
      if (land) {
        drawTexture(transform, x, y, radius);
        drawLines(land.boundaries, transform, x, y, radius, "rgba(153,147,225,.28)", .62);
        drawLines(land.coast, transform, x, y, radius, "rgba(175,170,248,.68)", .8);
      }
      context.restore();
      drawRim(x, y, radius);
      if (stationary && backdropContext) {
        backdrop.width = canvas.width;
        backdrop.height = canvas.height;
        backdropContext.drawImage(canvas, 0, 0);
        cachedBackdrop = {lon: camera.lon, lat: camera.lat, radius, land};
      }
    }

    function paint(now) {
      frame = 0;
      if (!(active && visible && width && height) || document.hidden) return;
      const moving = followCamera(delta(now), now);
      const radius = Math.min(width * .54, height * .61) * camera.scale;
      const x = width * .5;
      const y = height * .64;
      const cosLon = Math.cos(camera.lon), sinLon = Math.sin(camera.lon);
      const cosLat = Math.cos(camera.lat), sinLat = Math.sin(camera.lat);
      const transform = ([px, py, pz]) => {
        const depth = px * sinLon + pz * cosLon;
        return [px * cosLon - pz * sinLon, py * cosLat - depth * sinLat, py * sinLat + depth * cosLat];
      };
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      drawBackdrop(transform, x, y, radius, !moving && !drag && (!spinning || now < spinAfter));
      drawCities(now, transform, x, y, radius);
      if (spinning || moving || (!motion.matches && cities.length)) schedule();
    }

    function hitAt(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      let closest = null;
      let distance = 13 * 13;
      for (const hit of hits) {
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
    listen(motion, "change", () => { if (motion.matches) setSpinning(false); });
    listen(document, "visibilitychange", () => { if (!document.hidden) schedule(); });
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

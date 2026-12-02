"use strict";

let orbitTexture;

function makeOrbitTexture() {
  const texture = document.createElement("canvas");
  texture.width = 768;
  texture.height = 640;
  const ctx = texture.getContext("2d");
  if (!ctx) return texture;
  const centerX = 384, centerY = 320, radius = 216;

  let light = ctx.createRadialGradient(centerX-60,centerY-20,12,centerX,centerY,radius*1.58);
  light.addColorStop(0,"#e07a5f44");
  light.addColorStop(.53,"#c6634224");
  light.addColorStop(.79,"#a84e320e");
  light.addColorStop(1,"#a84e3200");
  ctx.fillStyle = light;
  ctx.fillRect(0,0,texture.width,texture.height);

  function orbit(rx,ry,angle,color) {
    ctx.beginPath();
    ctx.ellipse(centerX,centerY,rx,ry,angle,0,Math.PI*2);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  orbit(302,111,-.31,"#e07a5f58");
  orbit(336,152,-.31,"#e07a5f24");
  orbit(294,108,.39,"#f2cc8f32");
  ctx.beginPath();
  ctx.arc(centerX,centerY,radius,0,Math.PI*2);
  light = ctx.createRadialGradient(centerX-75,centerY-86,15,centerX+11,centerY+22,radius*1.12);
  light.addColorStop(0,"#2e221e");
  light.addColorStop(.52,"#1d1716");
  light.addColorStop(.83,"#14100f");
  light.addColorStop(1,"#0e0c0b");
  ctx.fillStyle = light;
  ctx.fill();
  ctx.strokeStyle = "#e07a5f88";
  ctx.lineWidth = 1.15;
  ctx.stroke();

  ctx.save();
  ctx.clip();
  const tilt = -.23;
  const sinTilt = Math.sin(tilt), cosTilt = Math.cos(tilt);
  for (let lat = -1.44; lat <= 1.44; lat += .077) {
    const row = Math.cos(lat), y = Math.sin(lat);
    const columns = Math.max(8,Math.round(89*row));
    for (let column = 0; column < columns; column++) {
      const longitude = column/columns*Math.PI*2;
      const z = row*Math.cos(longitude);
      if (z < .025) continue;
      const x = row*Math.sin(longitude);
      const px = centerX + radius*(x*cosTilt-y*sinTilt);
      const py = centerY + radius*(x*sinTilt+y*cosTilt);
      const texture = Math.sin(longitude*4+lat*1.9) + .8*Math.cos(lat*8-longitude*2) + .36*Math.sin(longitude*12+lat*17);
      const active = texture > .15;
      ctx.globalAlpha = (.21+.52*z)*(active ? .72 : .35);
      ctx.fillStyle = x > .2 ? "#f2cc8f" : "#e07a5f";
      ctx.beginPath();
      ctx.arc(px,py,(active ? 1.8 : 1.0)*(.55+z*.46),0,Math.PI*2);
      ctx.fill();
    }
  }
  ctx.restore();
  orbit(215,62,-.36,"#f2cc8f32");
  orbit(114,216,.29,"#e07a5f36");
  orbit(183,216,-.21,"#d977452a");

  for (const [x,y,color] of [[129,398,"#e07a5f"],[627,226,"#f2cc8f"],[268,333,"#d97745"],[509,385,"#81b29a"]]) {
    const glow = ctx.createRadialGradient(x,y,0,x,y,17);
    glow.addColorStop(0,color);
    glow.addColorStop(.22,color+"5c");
    glow.addColorStop(1,color+"00");
    ctx.fillStyle = glow;
    ctx.fillRect(x-17,y-17,34,34);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x,y,2,0,Math.PI*2);
    ctx.fill();
  }
  return texture;
}

function drawOrbit(context, x, y, radius, opacity = 1) {
  if (radius < 1) return;
  orbitTexture ||= makeOrbitTexture();
  const scale = radius / 216;
  const width = orbitTexture.width * scale, height = orbitTexture.height * scale;
  const previousAlpha = context.globalAlpha;
  context.globalAlpha = opacity;
  context.drawImage(orbitTexture,x-width/2,y-height/2,width,height);
  context.globalAlpha = previousAlpha;
}

for (const canvas of document.querySelectorAll("[data-orbit]")) {
  let frame;
  new ResizeObserver(([{contentRect: {width, height}}]) => {
    if (!width || !height) {
      if (frame) canvas.width = canvas.height = 1;
      frame = undefined;
      return;
    }
    const ratio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(1_000_000 / (width * height)));
    if (frame?.width === width && frame?.height === height && frame?.ratio === ratio) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    context.setTransform(ratio,0,0,ratio,0,0);
    drawOrbit(context,width*.51,height*.49,Math.min(width*.43,height*.38));
    frame = {width, height, ratio};
  }).observe(canvas);
}

"use strict";

let orbitTexture;

function makeOrbitTexture() {
  const texture = document.createElement("canvas");
  texture.width = 512;
  texture.height = 426;
  const ctx = texture.getContext("2d");
  if (!ctx) return texture;
  ctx.scale(512 / 768, 426 / 640);
  const centerX = 384, centerY = 320, radius = 216;

  let light = ctx.createRadialGradient(centerX-60,centerY-20,12,centerX,centerY,radius*1.58);
  light.addColorStop(0,"#6653ec52");
  light.addColorStop(.53,"#6245d32b");
  light.addColorStop(.79,"#5833ce10");
  light.addColorStop(1,"#5833ce00");
  ctx.fillStyle = light;
  ctx.fillRect(0,0,768,640);

  function orbit(rx,ry,angle,color) {
    ctx.beginPath();
    ctx.ellipse(centerX,centerY,rx,ry,angle,0,Math.PI*2);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  orbit(302,111,-.31,"#7268e65c");
  orbit(336,152,-.31,"#7268e626");
  orbit(294,108,.39,"#596fff34");
  ctx.beginPath();
  ctx.arc(centerX,centerY,radius,0,Math.PI*2);
  light = ctx.createRadialGradient(centerX-75,centerY-86,15,centerX+11,centerY+22,radius*1.12);
  light.addColorStop(0,"#2f236b");
  light.addColorStop(.52,"#1d1b49");
  light.addColorStop(.83,"#10132d");
  light.addColorStop(1,"#0b1024");
  ctx.fillStyle = light;
  ctx.fill();
  ctx.strokeStyle = "#8477ef90";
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
      ctx.fillStyle = x > .2 ? "#759cff" : "#a48bff";
      ctx.beginPath();
      ctx.arc(px,py,(active ? 1.8 : 1.0)*(.55+z*.46),0,Math.PI*2);
      ctx.fill();
    }
  }
  ctx.restore();
  orbit(215,62,-.36,"#9d85fc31");
  orbit(114,216,.29,"#7b89fb37");
  orbit(183,216,-.21,"#7e73e62b");

  for (const [x,y,color] of [[129,398,"#a085ff"],[627,226,"#63d2ff"],[268,333,"#997bff"],[509,385,"#6da6ff"]]) {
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
  const width = 768 * scale, height = 640 * scale;
  const previousAlpha = context.globalAlpha;
  context.globalAlpha = opacity;
  context.drawImage(orbitTexture,x-width/2,y-height/2,width,height);
  context.globalAlpha = previousAlpha;
}

function releaseOrbitTexture() {
  if (orbitTexture) {
    orbitTexture.width = orbitTexture.height = 1;
    orbitTexture = undefined;
  }
}

for (const canvas of document.querySelectorAll("[data-orbit]")) {
  let frame;
  new ResizeObserver(([{contentRect: {width, height}}]) => {
    if (!width || !height) {
      if (frame) canvas.width = canvas.height = 1;
      frame = undefined;
      releaseOrbitTexture();
      return;
    }
    const ratio = Math.min(devicePixelRatio || 1, 1.5, Math.sqrt(450_000 / (width * height)));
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

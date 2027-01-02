// SPDX-License-Identifier: GPL-3.0-or-later
//
// Draws one live wallpaper on the whole page. The art is painted by code
// (scenes/), a WebGL shader moves it. The renderer (vilna-live-wallpaper)
// calls window.live.pause(); while paused nothing is scheduled at all, so
// the GPU and the processor sleep and the last frame stays on screen.

'use strict';

const FPS = 30;
const MAX_WIDTH = 1920;
const canvasElement = document.getElementById('c');
const gl = canvasElement.getContext('webgl', {antialias: false, powerPreference: 'low-power'});
const id = location.hash.slice(1);
const data = DATA.find(d => d.id === id);
const VS = 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}';
let scene = null, program = null, time = 8, last = 0, request = 0, paused = false, failed = false;

function shader(type, source) {
    const s = gl.createShader(type);
    gl.shaderSource(s, source);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS))
        throw new Error(gl.getShaderInfoLog(s));
    return s;
}

function link(source) {
    const p = gl.createProgram();
    gl.attachShader(p, shader(gl.VERTEX_SHADER, VS));
    gl.attachShader(p, shader(gl.FRAGMENT_SHADER, source));
    gl.bindAttribLocation(p, 0, 'a');
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS))
        throw new Error(gl.getProgramInfoLog(p));
    const uniforms = {};
    return {p, u: n => n in uniforms ? uniforms[n] : (uniforms[n] = gl.getUniformLocation(p, n))};
}

function texture(filter) {
    const x = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, x);
    for (const [key, value] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
        [gl.TEXTURE_MIN_FILTER, filter], [gl.TEXTURE_MAG_FILTER, filter]])
        gl.texParameteri(gl.TEXTURE_2D, key, value);
    return x;
}

function upload(image) {
    const x = texture(gl.LINEAR);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    return x;
}

// The black hole traces light once, into floating point textures.
function bake(w, h, pass) {
    if (!gl.getExtension('OES_texture_float'))
        throw new Error('no float textures');
    gl.getExtension('WEBGL_color_buffer_float');
    const x = texture(gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.FLOAT, null);
    const frame = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, x, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE)
        throw new Error('no drawing into float textures');
    const g = link(data.bake);
    gl.useProgram(g.p);
    gl.viewport(0, 0, w, h);
    gl.uniform2f(g.u('uRes'), w, h);
    gl.uniform1f(g.u('uPass'), pass);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.deleteFramebuffer(frame);
    return x;
}

function build(w, h) {
    if (scene && scene.w === w && scene.h === h)
        return;
    scene?.textures.forEach(([, x]) => gl.deleteTexture(x));
    const made = PAINT[id] ? PAINT[id](w, h) : {tex: []};
    const textures = (made.tex ?? []).map((image, i) => [`uTex${i}`, upload(image)]);
    if (made.bake) {
        for (let pass = 0; pass < 2; pass++)
            textures.push([`uBake${pass}`, bake(w, h, pass)]);
    }
    scene = {w, h, textures, frame: made.frame};
}

function draw() {
    const ratio = Math.min(devicePixelRatio || 1, MAX_WIDTH / innerWidth);
    const w = Math.max(1, Math.round(innerWidth * ratio)), h = Math.max(1, Math.round(innerHeight * ratio));
    if (canvasElement.width !== w || canvasElement.height !== h) {
        canvasElement.width = w;
        canvasElement.height = h;
    }
    build(w, h);
    program ??= link(data.frag);
    gl.viewport(0, 0, w, h);
    gl.useProgram(program.p);
    scene.textures.forEach(([name, x], i) => {
        gl.activeTexture(gl.TEXTURE0 + i);
        gl.bindTexture(gl.TEXTURE_2D, x);
        gl.uniform1i(program.u(name), i);
    });
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform2f(program.u('uRes'), w, h);
    gl.uniform1f(program.u('uTime'), time);
    gl.uniform2f(program.u('uPointer'), 0, 0);
    // Silk: sapphire and turquoise.
    gl.uniform3fv(program.u('uTint'), [0.09, 0.14, 0.56]);
    gl.uniform3fv(program.u('uTint2'), [0.03, 0.52, 0.56]);
    scene.frame?.(gl, program, time);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
}

function tick(now) {
    request = 0;
    const seconds = (now - last) / 1000;
    if (seconds >= 1 / (FPS + 1)) {
        last = now;
        if (!paused)
            time += Math.min(seconds, 0.1);
        try {
            draw();
        } catch (error) {
            failed = true;
            document.title = `error: ${error.message}`;
            return;
        }
        // One frame is drawn even when paused from the start.
        if (paused)
            return;
    }
    schedule();
}

function schedule() {
    if (!request && !failed)
        request = requestAnimationFrame(tick);
}

window.live = {
    pause(value) {
        paused = Boolean(value);
        if (!paused)
            schedule();
    },
};

if (!gl || !data) {
    document.title = 'error: no WebGL or no such wallpaper';
} else {
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    addEventListener('resize', () => {
        last = 0;
        schedule();
    });
    schedule();
}

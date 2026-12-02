.pragma library
// Native Qt Quick Canvas rendering of the owner-supplied signal reference.
const amplitudes = {
    boot: 4,
    idle: 15,
    listen: 19,
    work: 30,
    answer: 23,
    voice: 48,
    done: 4,
    alert: 28,
    offline: 0,
    hold: 0
};
const f = (v, d = 0) => Number.isFinite(v) ? v : d,
    cl = (v, a = 0, b = 1) => Math.min(b, Math.max(a, f(v, a))),
    ease = x => {
        x = cl(x);
        return x * x * (3 - 2 * x)
    },
    env = u => Math.pow(cl(Math.sin(Math.PI * cl(u))), 1.5);

function pointAt(p, length) {
    let step = p.edges[0];
    for (const edge of p.edges) {
        step = edge;
        if (length <= edge.end) break;
    }
    const q = cl(1 - (step.end - length) / step.size);
    return {
        x: step.a[0] + q * (step.b[0] - step.a[0]),
        y: step.a[1] + q * (step.b[1] - step.a[1])
    };
}

function create(profile, source, count) {
    let seed = 71;
    const rand = () => {
        seed = seed * 16807 % 2147483647;
        return seed / 2147483647
    };
    const particles = Array.from({
        length: count
    }, () => ({
        u: rand(),
        v: rand() * 2 - 1,
        z: rand(),
        p: rand() * 6.283,
        r: .35 + rand() * .85
    }));
    for (const particle of particles) particle.envelope = env(particle.u);
    const dust = Array.from({
        length: 65
    }, () => ({
        x: rand(),
        y: rand(),
        z: rand(),
        p: rand() * 6.283
    }));
    const paths = JSON.parse(source),
        samples = [];
    for (const p of paths) {
        p.edges = [];
        p.len = 0;
        for (const part of p.parts)
            for (let i = 1; i < part.length; i++) {
                const a = part[i - 1],
                    b = part[i],
                    size = Math.hypot(b[0] - a[0], b[1] - a[1]);
                if (size) {
                    p.len += size;
                    p.edges.push({
                        a: a,
                        b: b,
                        size: size,
                        end: p.len,
                        move: i === 1
                    });
                }
            }
        const n = Math.ceil(p.len * 2);
        for (let i = 0; i < n; i++) {
            const pt = pointAt(p, i / n * p.len);
            samples.push({
                x: pt.x,
                y: pt.y,
                kind: p.kind
            });
        }
    }
    return {
        particles: particles,
        shades: Array.from({length: 16}, () => []),
        dust: dust,
        paths: paths,
        samples: samples,
        envelope: Array.from({length: 145}, (_, i) => env(i/144)),
        rgb: profile === 'marvin' ? [166, 212, 255] : [255, 181, 94],
        amp: 0,
        scatter: 0
    };
}

function ellipse(ctx, x, y, rx, ry) {
    if (rx <= 0 || ry <= 0) return;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(rx, ry);
    ctx.arc(0, 0, 1, 0, Math.PI * 2);
    ctx.restore();
}

function drawIdentity(ctx, model, w, h, mar, t, hold, mr, wr, fade) {
    let mi = 0,
        wi = 0;
    for (const p of model.paths) {
        const mark = p.kind === 'mark',
            j = mark ? mi++ : wi++;
        const progress = hold ? 1 : ease((t - (mark ? .6 + j * .22 : 1.45 + j * .1)) / (mark ? 1.05 : .75));
        const cutoff = progress * p.len;
        if (cutoff <= 0) continue;
        ctx.save();
        ctx.translate(w / 2, mark ? h / 2 - 88 : h / 2 + 15);
        const ls = mark ? 1 : Math.min(w * .76 / 340, 1);
        ctx.scale(ls, ls);
        ctx.translate(mark ? -50 : -170, mark ? -50 : -35);
        ctx.lineJoin = "bevel";
        ctx.lineWidth = p.width;
        ctx.strokeStyle = mar ? "#a6d4ff" : "#ffb55e";
        ctx.globalAlpha = (mark ? mr : wr) * fade * p.opacity;
        ctx.beginPath();
        for (const e of p.edges) {
            if (e.move) ctx.moveTo(e.a[0], e.a[1]);
            if (e.end <= cutoff) {
                ctx.lineTo(e.b[0], e.b[1]);
            } else {
                const end = pointAt(p, cutoff);
                ctx.lineTo(end.x, end.y);
                break;
            }
        }
        ctx.stroke();
        ctx.restore();
    }
}

function glow(ctx, x, y, r, c, a) {
    if (![x, y, r].every(Number.isFinite) || r <= 0) return;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(${c},${cl(a)})`);
    g.addColorStop(1, `rgba(${c},0)`);
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2)
}

function formation(profile, t) {
    return ease((t - 3.65) / (profile === 'marvin' ? 1.9 : 1.65));
}

function paint(ctx, w, h, profile, mode, t, clock, intensity, model, dt, sharedArtwork) {
    const mar = profile === 'marvin',
        duration = mar ? 6.4 : 6.2,
        ms = 3.65,
        md = mar ? 1.9 : 1.65;
    const boot = mode === 'boot',
        hold = mode === 'hold',
        morph = boot ? formation(profile,t) : hold ? 0 : 1,
        gather = boot ? 1 - ease((t - (mar ? .35 : .6)) / (mar ? 1.5 : 1.3)) : 0,
        fade = boot ? 1 - ease((t - ms) / (mar ? .75 : .65)) : hold ? 1 : 0,
        mr = boot ? ease((t - .65) / 1.1) : hold ? 1 : 0,
        wr = boot ? ease((t - 1.55) / .9) : hold ? 1 : 0;
    const dest = mode === 'alert' ? [255, 100, 76] : mode === 'done' ? [133, 239, 178] : mode === 'offline' ? [85, 100, 115] : mar ? [166, 212, 255] : [255, 181, 94];
    let rgb = model.rgb.map((v, i) => cl(v + (dest[i] - v) * (1 - Math.exp(-dt * 5)), 0, 255));
    model.rgb = rgb;
    const c = rgb.map(Math.round).join(',');
    let target = amplitudes[mode] * intensity;
    if (mode === 'voice') target *= .3 + .7 * Math.abs(Math.sin(t * 3.1) * Math.cos(t * 2.2));
    if (mode === 'done') target += 45 * Math.exp(-t * 2.2);
    if (mode === 'idle' && mar) target *= 1 + .4 * Math.sin(clock * .8);
    if (boot && t > ms) target += 53 * Math.exp(-Math.pow((t - 4.7) * 2.2, 2)) * intensity;
    let amp = cl(model.amp + (target - model.amp) * (1 - Math.exp(-dt * 6)), 0, 110);
    model.amp = amp;
    let scatter = cl(model.scatter + ((mode === 'offline' ? 1 : 0) - model.scatter) * (1 - Math.exp(-dt * 3)));
    model.scatter = scatter;
    const cy = h * .5,
        left = w * .055,
        span = w * .89,
        scale = Math.min(1, w / 440),
        ls = Math.min(w * .76 / 340, 1);
    ctx.clearRect(0, 0, w, h);
    for (const p of model.dust) {
        ctx.fillStyle = `rgba(${c},${(.025+p.z*.085)*(.6+.4*Math.sin(clock+p.p))})`;
        ctx.fillRect(p.x * w, mar ? (p.y * h - clock * (2 + p.z * 6) % h + h) % h : p.y * h, .7 + p.z, .7 + p.z)
    }

    function wave(u, k = 0, envelope = env(u)) {
        let v = mar ? Math.sin(u * 36 - clock * 4 + k) * .62 + Math.sin(u * 81 + clock * 5 + k * .7) * .23 + Math.sin(u * 13 - clock * 2) * .25 : Math.round((Math.sin(u * 48 - clock * 5 + k) * .7 + Math.sin(u * 96 + clock * 6 + k) * .3) * 7) / 7;
        if (mode === 'listen') v *= mar ? Math.exp(-Math.pow((u - .5) * 3, 2)) : .5 + .5 * Math.sin(u * 20 - clock * 4);
        return amp * scale * envelope * v
    }
    if (boot && t < 1.5) {
        const q = ease(t / 1.5),
            a = Math.sin(q * Math.PI);
        glow(ctx, w / 2, cy - (mar ? 45 : 0), 25 + q * 85, c, .5 * a);
        if (!mar) {
            ctx.fillStyle = `rgba(${c},${a})`;
            ctx.fillRect(w / 2 - q * span / 2, cy, q * span, 1)
        }
    }
    ctx.globalCompositeOperation = 'lighter';
    // Group tiny particles by opacity to submit a handful of paths to QPainter.
    const shades = model.shades;
    for (const bucket of shades) bucket.length = 0;
    const stride = boot ? 1 : mode === 'idle' ? 4 : 2;
    for (let i = 0; i < model.particles.length; i += stride) {
        const p = model.particles[i], e = p.envelope,
            depth = p.z * 2 - 1,
            twist = depth * Math.cos(p.u * 9 - clock * .65) - p.v * Math.sin(p.u * 9 - clock * .65);
        let wx = left + p.u * span + (mar ? depth * e * 12 : 0),
            wy = cy + wave(p.u, depth * .8, e) + (mar ? twist : p.v) * e * (7 + amp * (mar ? .7 : .4)) * scale;
        if (!mar) {
            wx = left + Math.round(p.u * 90) / 90 * span;
            wy = cy + Math.round((wy - cy) / 3) * 3
        }
        if (mode === 'work') wy += p.v * Math.exp(-Math.pow((p.u - (t * .45) % 1) * 13, 2)) * (mar ? 25 : 10);
        const s = model.samples[i * 7 % model.samples.length] || {
                x: 170,
                y: 35,
                kind: 'word'
            },
            lx = s.kind === 'mark' ? w / 2 + s.x - 50 : w / 2 + (s.x - 170) * ls,
            ly = s.kind === 'mark' ? cy - 88 + s.y - 50 : cy + 15 + (s.y - 35) * ls,
            delay = .3 * p.z,
            q = boot ? ease((t - ms - delay) / (md - delay)) : morph;
        let x = lx * (1 - q) + wx * q,
            y = ly * (1 - q) + wy * q,
            spread = gather + scatter;
        if (mar) {
            x += Math.sin(p.p + clock * .45 + gather * 3.5) * spread * w * .33;
            y += Math.cos(p.p + clock * .55 + gather * 3.5) * spread * 125;
            if (boot) {
                x += Math.sin(p.p) * Math.sin(q * Math.PI) * 38;
                y += Math.cos(p.p) * Math.sin(q * Math.PI) * 48
            }
        } else {
            x += (p.u - .5) * spread * w * .9;
            y += Math.sign(p.v) * spread * (35 + p.z * 80)
        }
        const alpha = (.08 + p.z * .43) * (.75 + .25 * Math.sin(clock * 1.5 + p.p))
            * (1 - scatter * .75) * (1 - fade * (s.kind === 'mark' ? mr : wr) * .86)
            * (boot ? ease(t / .6) : 1) * (sharedArtwork ? cl((duration - t) / .42) : 1);
        const bucket = Math.min(15, Math.round(alpha * 30));
        if (bucket > 0) shades[bucket].push(x, y, p.r * (mar ? .7 + p.z * .55 : 1));
    }
    for (let bucket = 1; bucket < shades.length; ++bucket) {
        const points = shades[bucket];
        if (!points.length) continue;
        ctx.fillStyle = 'rgba(' + c + ',' + bucket / 30 + ')';
        ctx.beginPath();
        for (let j = 0; j < points.length; j += 3) {
            const x = points[j], y = points[j+1], r = points[j+2];
            if (mar) {
                ctx.moveTo(x+r, y);
                ctx.arc(x, y, r, 0, 6.283);
            } else {
                ctx.rect(x, y, r * 1.6, r * .85);
            }
        }
        ctx.fill();
    }
    ctx.globalCompositeOperation = 'source-over';
    if (morph > .01 && !sharedArtwork)
        for (let k = 0; k < (mar ? 9 : 5); k++) {
            const center = mar ? 4 : 2,
                z = (k - center) / center;
            ctx.beginPath();
            const pointStep = mode === 'idle' ? 2 : 1;
            for (let i = 0; i <= 144; i += pointStep) {
                const u = i / 144, envelope = model.envelope[i],
                    x = left + u * span,
                    y = cy + wave(u, z * .8, envelope) + z * envelope * (6 + amp * .48) * (mar ? Math.cos(u * 8 - clock * .7) : 1);
                if (!i) ctx.moveTo(x, y);
                else ctx.lineTo(x, y)
            }
            // Reuse the wave path for its luminous rim. A full-surface blur of
            // the centre stroke is particularly expensive in Qt's raster backend.
            if (k === center) {
                ctx.strokeStyle = 'rgba(' + c + ',' + .09 * morph * (1-scatter) + ')';
                ctx.lineWidth = mar ? 7 : 4;
                ctx.stroke();
            }
            ctx.strokeStyle = `rgba(${c},${(k===center?.92:.12)*morph*(1-scatter)})`;
            ctx.lineWidth = k === center ? 1.6 : .65;
            ctx.stroke();
        }
    if (boot && t > 2.2 && t < ms) {
        const q = ease((t - 2.2) / (ms - 2.2)),
            a = Math.sin(q * Math.PI);
        if (mar) {
            for (const p of model.paths.filter(p => p.kind === 'mark')) {
                const pt = pointAt(p, p.len * q);
                glow(ctx, w / 2 + pt.x - 50, cy - 88 + pt.y - 50, 24, c, .5 * a)
            }
        } else {
            const x = left + q * span;
            ctx.fillStyle = `rgba(${c},${.6*a})`;
            ctx.fillRect(x, cy - 140, 1, 205);
            glow(ctx, x, cy - 30, 42, c, .23 * a)
        }
    }
    if (boot && t > ms && t < ms + md) {
        const q = ease((t - ms) / md),
            a = Math.sin(q * Math.PI);
        glow(ctx, w / 2, cy, w * .45, c, .32 * a * intensity);
        for (const side of [-1, 1]) glow(ctx, w / 2 + side * q * span / 2, cy, 38, c, .5 * a);
        ctx.strokeStyle = `rgba(${c},${.3*a})`;
        ctx.beginPath();
        if (mar) ellipse(ctx, w / 2, cy, 15 + q * span * .55, 5 + q * span * .12, 0, 0, 6.283);
        else {
            ctx.moveTo(w / 2 - q * span / 2, cy);
            ctx.lineTo(w / 2 + q * span / 2, cy)
        }
        ctx.stroke()
    }
    if (mode === 'listen' && mar)
        for (let j = 0; j < 3; j++) {
            const q = (t * .55 + j / 3) % 1,
                r = 20 + q * 70;
            ctx.strokeStyle = `rgba(${c},${.2*(1-q)})`;
            ctx.beginPath();
            ellipse(ctx, w / 2, cy, r * 1.6, r * .65, 0, 0, 6.283);
            ctx.stroke()
        }
    if (['work', 'listen', 'alert'].includes(mode))
        for (let j = 0; j < 2; j++) {
            const u = (t * (mar ? .48 : .65) + j * .5) % 1,
                x = left + u * span,
                y = cy + wave(u);
            glow(ctx, x, y, mar ? 32 : 18, c, .35 * env(u));
            if (!mar) {
                ctx.fillStyle = `rgba(${c},${.6*env(u)})`;
                ctx.fillRect(x, cy - 50, 1, 100)
            }
        }
    if (mode === 'answer') {
        // Outward signal travels from the centre to both edges during delivery.
        const phase = (t * (mar ? .65 : .8)) % 1;
        for (const side of [-1, 1]) {
            const u = .5 + side * phase / 2;
            const x = left + u * span, y = cy + wave(u);
            glow(ctx, x, y, mar ? 25 : 14, c, .65 * (1 - phase));
            if (!mar) {
                ctx.fillStyle = 'rgba(' + c + ',' + (1 - phase) + ')';
                ctx.fillRect(x - 3, y - 3, 6, 6);
            }
        }
    }
    if (mode === 'voice' && !mar)
        for (let i = 0; i < 40; i++) {
            const u = i / 39,
                bar = 4 + amp * env(u) * Math.abs(Math.sin(i * .8 - clock * 6));
            ctx.fillStyle = `rgba(${c},.18)`;
            ctx.fillRect(left + u * span, cy - bar, 2, bar * 2)
        }
    if (mode === 'done' && t < 2.2)
        for (let j = 0; j < 3; j++) {
            const age = t - j * .16;
            if (age <= 0) continue;
            const r = age * w * .36;
            ctx.strokeStyle = `rgba(${c},${Math.max(0,.38-age*.19)})`;
            ctx.beginPath();
            if (mar) ellipse(ctx, w / 2, cy, r * 1.5, r * .45, 0, 0, 6.283);
            else ctx.rect(w / 2 - r, cy - 25, r * 2, 50);
            ctx.stroke()
        }
    if (mode === 'alert' && !mar) {
        ctx.strokeStyle = `rgba(${c},${.2+.15*Math.sin(t*4)})`;
        ctx.strokeRect(18, 18, Math.max(0, w - 36), Math.max(0, h - 36))
    }
    if (boot || hold) drawIdentity(ctx, model, w, h, mar, t, hold, mr, wr, sharedArtwork ? .36 + .64 * fade : fade);
}
/* Human-reviewed positive fixture for the trusted photo contract; not published to FoamLens. */
(function (root) {
    'use strict';
    function drawPhotoAnnotations(ctx, metadata = {}, options = {}) {
        const w = ctx.canvas.width, h = ctx.canvas.height;
        if (!(w > 0 && h > 0)) return;
        const s = Math.min(w, h), pad = s * 0.025, font = s * 0.026;
        const { gradientStops, minValue, maxValue, units, time, axesImage } = metadata;
        const validStops = Array.isArray(gradientStops) && gradientStops.length >= 2 &&
            gradientStops.every((p, i) => p && Number.isFinite(p.offset) && p.offset >= 0 &&
                p.offset <= 1 && typeof p.color === 'string' && p.color.trim() &&
                (!i || p.offset >= gradientStops[i - 1].offset)) &&
            gradientStops[0].offset === 0 && gradientStops[gradientStops.length - 1].offset === 1;
        const legend = options.showLegend === true && validStops &&
            Number.isFinite(minValue) && Number.isFinite(maxValue) && minValue <= maxValue;
        const showTime = options.showTime === true && Number.isFinite(time);
        const axes = options.showAxes === true && axesImage;
        if (!legend && !showTime && !axes) return;
        function panel(x, y, width, height) {
            ctx.fillStyle = 'rgba(0,0,0,0.78)';
            ctx.fillRect(x, y, width, height);
        }
        ctx.save();
        try {
            ctx.setTransform(1, 0, 0, 1, 0, 0);
            ctx.globalAlpha = 1;
            ctx.globalCompositeOperation = 'source-over';
            ctx.font = font + 'px sans-serif';
            ctx.textBaseline = 'middle';
            if (showTime) {
                const label = 't = ' + time + ' s';
                const tw = ctx.measureText(label).width;
                const pw = Math.min(w - 2 * pad, tw + 2 * pad);
                panel(pad, pad, pw, font + pad);
                ctx.fillStyle = '#fff'; ctx.textAlign = 'left';
                ctx.fillText(label, pad * 1.5, pad + (font + pad) / 2, pw - pad);
            }
            if (legend) {
                const pw = Math.min(w * 0.48, s * 0.8), ph = s * 0.15;
                const x = pad, y = h - pad - ph, inner = pad * 0.5;
                const bx = x + inner, bw = pw - 2 * inner;
                let gradient;
                try {
                    gradient = ctx.createLinearGradient(bx, 0, bx + bw, 0);
                    gradientStops.forEach(p => gradient.addColorStop(p.offset, p.color));
                } catch (_) { gradient = null; }
                if (gradient) {
                    panel(x, y, pw, ph);
                    ctx.fillStyle = gradient;
                    ctx.fillRect(bx, y + inner, bw, ph * 0.34);
                    ctx.fillStyle = '#fff';
                    ctx.textAlign = 'left';
                    ctx.fillText(String(minValue), bx, y + ph * 0.62, bw * 0.46);
                    ctx.textAlign = 'right';
                    ctx.fillText(String(maxValue), bx + bw, y + ph * 0.62, bw * 0.46);
                    if (typeof units === 'string' && units.trim()) {
                        ctx.textAlign = 'center';
                        ctx.fillText(units, x + pw / 2, y + ph * 0.86, bw);
                    }
                }
            }
            if (axes) {
                const iw = axesImage.naturalWidth || axesImage.videoWidth || axesImage.width;
                const ih = axesImage.naturalHeight || axesImage.videoHeight || axesImage.height;
                if (Number.isFinite(iw) && Number.isFinite(ih) && iw > 0 && ih > 0) {
                    const scale = Math.min(s * 0.19 / iw, s * 0.19 / ih);
                    const aw = iw * scale, ah = ih * scale;
                    ctx.drawImage(axesImage, w - pad - aw, h - pad - ah, aw, ah);
                }
            }
        } finally { ctx.restore(); }
    }
    const api = { drawPhotoAnnotations };
    if (typeof module === 'object' && module && module.exports) module.exports = api;
    if (root) root.FoamLensPhotoAnnotations = api;
})(typeof window !== 'undefined' ? window : null);

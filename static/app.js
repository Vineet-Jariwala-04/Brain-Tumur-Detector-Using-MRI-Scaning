(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const csrf = () => document.querySelector('meta[name=csrf-token]').content;

  // theme + clock
  const themeBtn = $('#theme-btn');
  $$('#theme-btn').forEach(b => b.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('theme', next); } catch (e) {}
  }));
  const clock = $('#clock');
  if (clock) { const t = () => clock.textContent = new Date().toLocaleTimeString([], { hour12: false }); t(); setInterval(t, 1000); }

  // contour art: slow-rotating topographic rings
  $$('[data-contours]').forEach(svg => {
    let out = '';
    for (let k = 1; k <= 22; k++) {
      const r = k * 8.6, ph = k * 0.45; let d = '';
      for (let a = 0; a <= 360; a += 4) {
        const t = a * Math.PI / 180;
        const rr = r * (1 + 0.09 * Math.sin(3 * t + ph) + 0.05 * Math.sin(5 * t - ph * 1.7) + 0.03 * Math.cos(9 * t + ph));
        d += (a ? 'L' : 'M') + (Math.cos(t) * rr).toFixed(1) + ' ' + (Math.sin(t) * rr * 0.86).toFixed(1);
      }
      out += `<path d="${d}Z" opacity="${(1 - k / 30).toFixed(2)}"/>`;
    }
    svg.innerHTML = out + '<path d="M0 -190V190M-190 0H190" stroke-dasharray="2 6" opacity=".5"/>';
  });

  // signup: role note, age slider, OTP flow
  const form = $('#signup-form');
  if (form) {
    const note = $('#role-note'), age = $('#age'), ageV = $('#age-v');
    const notes = { user: 'Users see only their own record.', admin: 'The first admin is approved automatically. Every later admin must be approved by an existing admin.' };
    const syncRole = () => note.textContent = notes[form.role.value];
    $$('input[name=role]').forEach(r => r.addEventListener('change', syncRole)); syncRole();
    age.addEventListener('input', () => ageV.textContent = age.value);

    const email = $('#su-email'), send = $('#send-otp'), block = $('#otp-block'), status = $('#otp-status');
    const boxes = $$('#otp input'), verifyBtn = $('#verify-otp'), create = $('#create'), badge = $('#verified');
    let verified = '', timer = null;
    const say = (t, ok) => { status.textContent = t; status.className = 'status ' + (ok ? 'ok' : 'err'); };
    const post = async (url, body) => {
      const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() }, body: JSON.stringify(body) });
      let j = {}; try { j = await r.json(); } catch (e) {}
      return { ok: r.ok, ...j };
    };
    const setVerified = (v) => {
      verified = v; create.disabled = !v; badge.style.display = v ? 'flex' : 'none';
      block.classList.toggle('hidden', !!v || block.dataset.shown !== '1');
      if (v) { email.readOnly = true; send.classList.add('hidden'); }
    };
    const cooldown = (s) => {
      clearInterval(timer); send.disabled = true;
      timer = setInterval(() => { send.textContent = s > 0 ? `Resend in ${s}s` : 'Resend code'; if (s-- <= 0) { clearInterval(timer); send.disabled = false; } }, 1000);
    };
    email.addEventListener('input', () => { if (verified && email.value.trim().toLowerCase() !== verified) setVerified(''); });
    send.addEventListener('click', async () => {
      if (!email.checkValidity() || !email.value) { say('Enter a valid email first.', false); email.focus(); return; }
      send.disabled = true; say('Sending code...', true);
      const r = await post('/api/otp/send', { email: email.value, name: $('#name').value });
      if (!r.ok) { say(r.error || 'Could not send the code.', false); send.disabled = false; if (r.wait) cooldown(r.wait); return; }
      block.dataset.shown = '1'; block.classList.remove('hidden'); say(r.message, true); cooldown(r.wait || 45); boxes[0].focus();
    });
    boxes.forEach((b, i) => {
      b.addEventListener('input', () => { b.value = b.value.replace(/\D/g, '').slice(-1); if (b.value && boxes[i + 1]) boxes[i + 1].focus(); if (boxes.every(x => x.value)) verifyBtn.click(); });
      b.addEventListener('keydown', e => { if (e.key === 'Backspace' && !b.value && boxes[i - 1]) boxes[i - 1].focus(); });
      b.addEventListener('paste', e => { const d = (e.clipboardData.getData('text') || '').replace(/\D/g, '').slice(0, 6); if (d) { e.preventDefault(); boxes.forEach((x, j) => x.value = d[j] || ''); boxes[Math.min(d.length, 5)].focus(); if (d.length === 6) verifyBtn.click(); } });
    });
    verifyBtn.addEventListener('click', async () => {
      const code = boxes.map(b => b.value).join('');
      if (code.length < 6) { say('Enter all 6 digits.', false); return; }
      verifyBtn.disabled = true;
      const r = await post('/api/otp/verify', { email: email.value, code });
      verifyBtn.disabled = false;
      if (!r.ok) { say(r.error || 'Could not verify.', false); boxes.forEach(b => b.value = ''); boxes[0].focus(); return; }
      say(r.message, true); setVerified(email.value.trim().toLowerCase());
    });
    form.addEventListener('submit', e => { if (!verified) { e.preventDefault(); say('Verify your email first.', false); } });
  }

  // scan upload: drag-drop, preview, scanning animation
  const sf = $('#scan-form');
  if (sf) {
    const file = $('#file'), drop = $('#drop'), pv = $('#preview'), hint = $('#hint'), tag = $('#vtag');
    const show = f => {
      if (!f) return; $('#fname').textContent = f.name;
      pv.src = URL.createObjectURL(f); pv.classList.remove('hidden'); if (hint) hint.classList.add('hidden'); tag.textContent = 'Ready to analyze';
    };
    file.addEventListener('change', () => show(file.files[0]));
    ['dragover', 'dragenter'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
    ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
    drop.addEventListener('drop', e => { if (e.dataTransfer.files.length) { file.files = e.dataTransfer.files; show(file.files[0]); } });
    sf.addEventListener('submit', () => { drop.classList.add('busy'); tag.textContent = 'Analyzing...'; $('#analyze').disabled = true; });
  }

  // admin table: search + filter
  const tbl = $('#acct');
  if (tbl) {
    let f = 'all'; const q = $('#q'), none = $('#none');
    const apply = () => {
      let n = 0;
      $$('tbody tr', tbl).forEach(tr => {
        const ok = (f === 'all' || (f === 'locked' ? tr.dataset.locked === '1' : tr.dataset.role === f)) && tr.dataset.text.includes(q.value.trim().toLowerCase());
        tr.hidden = !ok; if (ok) n++;
      });
      none.classList.toggle('hidden', n > 0);
    };
    q.addEventListener('input', apply);
    $$('.chip').forEach(c => c.addEventListener('click', () => { f = c.dataset.f; $$('.chip').forEach(x => x.setAttribute('aria-pressed', x === c)); apply(); }));
  }
})();

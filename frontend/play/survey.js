// The consent page (consent.html) and the post-game survey (survey.html?room=<id>), one script.
// surveyLink() is for the player pages: the link they show once the game is over.
import { api, me, safeNext, topbar } from '../auth/auth.js';

export function surveyLink(roomId) {
  const a = document.createElement('a');
  a.className = 'pill yellow';
  a.href = `/play/survey.html?room=${encodeURIComponent(roomId)}`;
  a.textContent = 'Which players were AI? Tell us →';
  return a;
}

const $ = (id) => document.getElementById(id);
const say = (text, bad) => { $('status').textContent = text || ''; $('status').className = 'status' + (bad ? ' bad' : ''); };
const h = (tag, attrs = {}, ...kids) => { const el = Object.assign(document.createElement(tag), attrs); el.append(...kids); return el; };

if (typeof document !== 'undefined' && ['consent', 'survey'].includes(document.body.dataset.page)) {
  const user = await me();
  if (!user) location.replace('/auth/signin.html?next=' + encodeURIComponent(location.pathname + location.search));
  else { topbar($('top'), user); await (document.body.dataset.page === 'consent' ? consentPage() : surveyPage()); }
}

async function consentPage() {
  const next = safeNext(new URLSearchParams(location.search).get('next'), location.origin);
  const { text } = await api('/api/consent');
  // plain paragraphs: a "# " line is the heading, "- " lines are bullets; all through textContent
  $('text').replaceChildren(...text.split('\n').filter((l) => l.trim() && !l.startsWith('# ')).map((l) =>
    h('p', { className: l.startsWith('- ') ? 'bullet' : '' }, l.replace(/^- /, ''))));
  $('agree').onclick = async () => {
    try { await api('/api/consent', { method: 'POST', body: {} }); location.href = next; } catch (e) { say(e.message, true); }
  };
}

async function surveyPage() {
  const room = new URLSearchParams(location.search).get('room');
  let survey;
  try { survey = await api(`/api/rooms/${encodeURIComponent(room)}/survey`); } catch (e) { $('form').replaceChildren(h('p', {}, e.message), h('a', { className: 'pill white', href: '/play/' }, 'Back to your tables')); return; }
  const fields = survey.questions.map((q) => {
    if (q.type === 'players') {
      return h('fieldset', { className: 'pick' }, h('legend', {}, q.text),
        ...survey.players.map((name) => h('label', { className: 'chip pickable' },
          h('input', { type: 'checkbox', name: q.id, value: name }), ' ', name)));
    }
    return h('label', { className: 'field' }, q.text, h('textarea', { name: q.id, rows: 4, maxLength: 2000 }));
  });
  $('questions').replaceChildren(...fields);
  $('form').onsubmit = async (e) => {
    e.preventDefault();
    const answers = {};
    for (const q of survey.questions) {
      const inputs = [...$('form').querySelectorAll(`[name="${q.id}"]`)];
      answers[q.id] = q.type === 'players' ? inputs.filter((i) => i.checked).map((i) => i.value) : inputs[0].value;
    }
    try {
      await api(`/api/rooms/${encodeURIComponent(room)}/survey`, { method: 'POST', body: { answers } });
      $('form').replaceChildren(h('h2', {}, 'Thank you!'), h('a', { className: 'pill yellow', href: '/play/' }, 'Back to your tables'));
    } catch (err) { say(err.message, true); }
  };
}

/* Calendrier des cours : semaine du lundi au samedi, glisser-déposer à la souris ou au doigt. */
(() => {
  const H0 = 7, H1 = 20;          // plage horaire affichée
  const PXH = 48;                 // pixels par heure (doit rester égal au motif CSS de .cal-col)
  const PAS = 15;                 // aimantation en minutes
  const NB_JOURS = 6;             // lundi → samedi
  const PXM = PXH / 60;
  const TOTAL = (H1 - H0) * 60;

  const racine = document.getElementById('cal');
  const API = racine.dataset.api, CSRF = racine.dataset.csrf, URL_PRES = racine.dataset.presences;
  const LECTURE = racine.dataset.lecture === '1';   // espace étudiant : consultation seule
  const filtre = document.getElementById('cal-filtre');
  const grille = document.getElementById('cal-grille');
  const titre = document.getElementById('cal-titre');
  const statut = document.getElementById('cal-statut');
  const dlg = document.getElementById('dlg');
  const form = document.getElementById('dlg-form');
  const champ = nom => form.elements[nom];

  let lundi = debutSemaine(new Date());
  let cours = [];
  let colonnes = [];
  let derniereSalle = 'SALLE1';

  // ------------------------------------------------------------ dates
  function pad(n) { return String(n).padStart(2, '0'); }
  function iso(d) {
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:00`;
  }
  function hm(d) { return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
  function lire(s) {
    const [jour, heure = '00:00:00'] = s.split('T');
    const [a, m, j] = jour.split('-').map(Number);
    const [h, mi] = heure.split(':').map(Number);
    return new Date(a, m - 1, j, h, mi);
  }
  function debutSemaine(d) {
    const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    x.setDate(x.getDate() - ((x.getDay() + 6) % 7));
    return x;
  }
  function plusJours(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function memeJour(a, b) {
    return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  }
  function aMinutes(jour, m) { return new Date(jour.getFullYear(), jour.getMonth(), jour.getDate(), H0, m); }
  function minutesDe(d) { return (d.getHours() - H0) * 60 + d.getMinutes(); }
  function aimanter(m) { return Math.round(m / PAS) * PAS; }
  function borner(v, a, b) { return Math.min(Math.max(v, a), b); }
  const fmtJour = new Intl.DateTimeFormat('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' });
  const fmtLong = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' });
  const fmtCourt = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long' });

  function el(tag, classe) { const n = document.createElement(tag); if (classe) n.className = classe; return n; }

  // ------------------------------------------------------------ échanges avec le serveur
  function info(message, erreur = false) {
    statut.textContent = message;
    statut.className = 'cal-statut ' + (erreur ? 'ko' : 'ok');
    clearTimeout(info.minuteur);
    info.minuteur = setTimeout(() => { statut.textContent = ''; statut.className = 'cal-statut'; }, 5000);
  }

  async function api(methode, url, corps) {
    const r = await fetch(url, {
      method: methode, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
      body: corps ? JSON.stringify(corps) : undefined,
    });
    if (!(r.headers.get('Content-Type') || '').includes('application/json')) {
      throw new Error(r.status === 400 ? 'Requête refusée : recharge la page.' : 'Session expirée : reconnecte-toi.');
    }
    const data = await r.json();
    if (!r.ok) throw new Error(data.erreur || `Erreur ${r.status}`);
    return data;
  }

  async function charger() {
    construire();
    try {
      const groupe = filtre && filtre.value ? `&groupe=${encodeURIComponent(filtre.value)}` : '';
      cours = await api('GET', `${API}?start=${encodeURIComponent(iso(lundi))}&end=${encodeURIComponent(iso(plusJours(lundi, 7)))}${groupe}`);
    } catch (e) {
      cours = [];
      info(e.message, true);
    }
    afficher();
  }

  // ------------------------------------------------------------ grille
  function construire() {
    grille.innerHTML = '';
    grille.style.setProperty('--h', `${TOTAL * PXM}px`);
    const tete = el('div', 'cal-tete');
    tete.appendChild(el('div', 'cal-coin'));
    const corps = el('div', 'cal-corps');
    const heures = el('div', 'cal-heures');
    for (let h = H0; h < H1; h++) {
      const e = el('div', 'cal-heure');
      e.textContent = `${pad(h)}:00`;
      e.style.top = `${(h - H0) * PXH}px`;
      heures.appendChild(e);
    }
    corps.appendChild(heures);
    colonnes = [];
    const auj = new Date();
    for (let i = 0; i < NB_JOURS; i++) {
      const jour = plusJours(lundi, i);
      const estAuj = memeJour(jour, auj);
      const t = el('div', 'cal-jour-titre' + (estAuj ? ' aujourdhui' : ''));
      t.textContent = fmtJour.format(jour);
      tete.appendChild(t);
      const col = el('div', 'cal-col' + (estAuj ? ' aujourdhui' : ''));
      if (!LECTURE) col.addEventListener('pointerdown', e => { if (e.target === col) selectionner(e, col, i); });
      if (estAuj) {
        const m = minutesDe(auj);
        if (m >= 0 && m <= TOTAL) {
          const ligne = el('div', 'cal-maintenant');
          ligne.style.top = `${m * PXM}px`;
          col.appendChild(ligne);
        }
      }
      corps.appendChild(col);
      colonnes.push(col);
    }
    grille.append(tete, corps);
    const samedi = plusJours(lundi, NB_JOURS - 1);
    titre.textContent = lundi.getMonth() === samedi.getMonth()
      ? `Semaine du ${lundi.getDate()} au ${fmtLong.format(samedi)}`
      : `Semaine du ${fmtCourt.format(lundi)} au ${fmtLong.format(samedi)}`;
  }

  function placer(n, d, f) {
    const haut = borner(minutesDe(d), 0, TOTAL - PAS);
    const bas = memeJour(d, f) ? borner(minutesDe(f), haut + PAS, TOTAL) : TOTAL;
    n.style.top = `${haut * PXM}px`;
    n.style.height = `${Math.max((bas - haut) * PXM, 18)}px`;
  }

  function afficher() {
    colonnes.forEach(c => c.querySelectorAll('.cal-cours').forEach(n => n.remove()));
    const parJour = Array.from({ length: NB_JOURS }, () => []);
    for (const c of cours) {
      const d = lire(c.debut), f = lire(c.fin);
      const j = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - lundi) / 864e5);
      if (j >= 0 && j < NB_JOURS) parJour[j].push({ c, d, f, voie: 0, nbVoies: 1 });
    }
    parJour.forEach((liste, j) => {
      // Les cours qui se chevauchent sont mis côte à côte.
      liste.sort((a, b) => a.d - b.d || b.f - a.f);
      let grappe = [], finGrappe = 0;
      const fermer = () => {
        const voies = [];
        for (const x of grappe) {
          let v = voies.findIndex(fin => fin <= x.d);
          if (v === -1) { v = voies.length; voies.push(0); }
          voies[v] = x.f;
          x.voie = v;
        }
        grappe.forEach(x => { x.nbVoies = voies.length; });
        grappe = [];
      };
      for (const x of liste) {
        if (grappe.length && x.d >= finGrappe) fermer();
        grappe.push(x);
        finGrappe = Math.max(finGrappe, x.f);
      }
      fermer();
      liste.forEach(x => colonnes[j].appendChild(carte(x)));
    });
  }

  function carte({ c, d, f, voie, nbVoies }) {
    const n = el('div', 'cal-cours');
    n.dataset.id = c.id;
    n.style.setProperty('--c', c.couleur);
    n.style.left = `calc(${(voie * 100) / nbVoies}% + 2px)`;
    n.style.width = `calc(${100 / nbVoies}% - 4px)`;
    placer(n, d, f);
    const h = el('div', 'cal-h'); h.textContent = `${hm(d)}–${hm(f)}`;
    const t = el('div', 'cal-t'); t.textContent = c.intitule || 'Cours';
    const s = el('div', 'cal-s');
    s.textContent = LECTURE
      ? [c.salle, c.enseignant].filter(Boolean).join(' · ')
      : [c.salle, c.groupe || 'tous',
         c.nb_pointages ? `${c.nb_pointages} pointage${c.nb_pointages > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ');
    n.append(h, t, s);
    if (LECTURE && c.statut && c.statut !== 'a_venir') {
      const b = el('span', `badge ${CLASSES[c.statut] || 'neutre'}`);
      b.textContent = c.statut_libelle;
      n.append(b);
    }
    n.title = [`${c.intitule || 'Cours'}`, `${hm(d)}–${hm(f)}`, c.salle, c.groupe, c.enseignant].filter(Boolean).join('\n');
    if (LECTURE) {
      n.classList.add('lecture');
    } else {
      const poignee = el('div', 'cal-poignee'); poignee.title = 'Tirer pour changer la durée';
      n.append(poignee);
      n.addEventListener('pointerdown', e => glisser(e, n, c, d, f));
    }
    return n;
  }

  function colonneSous(x) {
    for (let i = 0; i < colonnes.length; i++) {
      const r = colonnes[i].getBoundingClientRect();
      if (x < r.right) return i;
    }
    return colonnes.length - 1;
  }

  // ------------------------------------------------------------ déplacer / redimensionner un cours
  function glisser(e, n, c, d, f) {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const redim = e.target.classList.contains('cal-poignee');
    const duree = f - d;
    const decalY = e.clientY - n.getBoundingClientRect().top;
    const x0 = e.clientX, y0 = e.clientY;
    let bouge = false, nd = d, nf = f;
    n.setPointerCapture(e.pointerId);

    const bouger = ev => {
      if (!bouge && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 4) return;
      bouge = true;
      n.classList.add('glisse');
      if (redim) {
        const r = n.parentElement.getBoundingClientRect();
        const m = borner(aimanter((ev.clientY - r.top) / PXM), minutesDe(d) + PAS, TOTAL);
        nd = d;
        nf = aMinutes(d, m);
      } else {
        const j = colonneSous(ev.clientX);
        const col = colonnes[j];
        if (n.parentElement !== col) col.appendChild(n);
        n.style.left = '2px';
        n.style.width = 'calc(100% - 4px)';
        const r = col.getBoundingClientRect();
        const m = borner(aimanter((ev.clientY - r.top - decalY) / PXM), 0, Math.max(0, TOTAL - duree / 6e4));
        nd = aMinutes(plusJours(lundi, j), m);
        nf = new Date(nd.getTime() + duree);
      }
      placer(n, nd, nf);
      n.querySelector('.cal-h').textContent = `${hm(nd)}–${hm(nf)}`;
    };

    const finir = async ev => {
      n.removeEventListener('pointermove', bouger);
      n.removeEventListener('pointerup', finir);
      n.removeEventListener('pointercancel', finir);
      n.classList.remove('glisse');
      if (ev.type === 'pointercancel') { afficher(); return; }
      if (!bouge) { ouvrir(c); return; }
      if (nd.getTime() === d.getTime() && nf.getTime() === f.getTime()) { afficher(); return; }
      try {
        await api('PATCH', `${API}/${c.id}`, { debut: iso(nd), fin: iso(nf) });
        info(redim ? 'Durée modifiée.' : `Cours déplacé au ${fmtJour.format(nd)}, ${hm(nd)}–${hm(nf)}.`);
      } catch (err) {
        info(err.message, true);
      }
      charger();
    };

    n.addEventListener('pointermove', bouger);
    n.addEventListener('pointerup', finir);
    n.addEventListener('pointercancel', finir);
  }

  // ------------------------------------------------------------ créer en glissant sur un créneau vide
  function selectionner(e, col, j) {
    if (e.button !== 0) return;
    e.preventDefault();
    const r = col.getBoundingClientRect();
    const jour = plusJours(lundi, j);
    const m0 = borner(Math.floor((e.clientY - r.top) / PXM / PAS) * PAS, 0, TOTAL - PAS);
    let m1 = Math.min(m0 + 60, TOTAL);   // simple clic : 1 h par défaut
    const fantome = el('div', 'cal-cours fantome');
    col.appendChild(fantome);
    const maj = () => {
      const a = Math.min(m0, m1), b = Math.max(m0, m1);
      placer(fantome, aMinutes(jour, a), aMinutes(jour, b));
      fantome.textContent = `${hm(aMinutes(jour, a))}–${hm(aMinutes(jour, b))}`;
    };
    maj();
    col.setPointerCapture(e.pointerId);
    const bouger = ev => {
      const m = borner(aimanter((ev.clientY - r.top) / PXM), 0, TOTAL);
      if (Math.abs(m - m0) >= PAS) { m1 = m; maj(); }
    };
    const finir = ev => {
      col.removeEventListener('pointermove', bouger);
      col.removeEventListener('pointerup', finir);
      col.removeEventListener('pointercancel', finir);
      fantome.remove();
      if (ev.type === 'pointercancel') return;
      const a = Math.min(m0, m1), b = Math.max(m0, m1);
      ouvrir(null, aMinutes(jour, a), aMinutes(jour, b));
    };
    col.addEventListener('pointermove', bouger);
    col.addEventListener('pointerup', finir);
    col.addEventListener('pointercancel', finir);
  }

  const CLASSES = { present: 'ok', retard: 'warn', absent: 'ko', justifie: 'info', non_pointe: 'neutre' };

  // ------------------------------------------------------------ fenêtre de saisie (administration)
  function ouvrir(c, d, f) {
    form.reset();
    form.dataset.id = c ? c.id : '';
    document.getElementById('dlg-titre').textContent = c ? 'Modifier le cours' : 'Nouveau cours';
    if (c) {
      d = lire(c.debut); f = lire(c.fin);
      champ('intitule').value = c.intitule || '';
      champ('salle').value = c.salle;
      champ('groupe').value = c.groupe || '';
    } else {
      champ('salle').value = derniereSalle;
    }
    champ('date').value = iso(d).slice(0, 10);
    champ('debut').value = hm(d);
    champ('fin').value = hm(f);
    document.getElementById('dlg-repeter').hidden = Boolean(c);
    document.getElementById('dlg-supprimer').hidden = !c;
    const lien = document.getElementById('dlg-presences');
    lien.hidden = !c;
    if (c) lien.href = URL_PRES.replace(/0$/, String(c.id));
    document.getElementById('dlg-erreur').textContent = '';
    dlg.showModal();
    champ('intitule').focus();
  }

  if (!LECTURE) {
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    const corps = {
      intitule: v.intitule, salle: v.salle, groupe: v.groupe,
      debut: `${v.date}T${v.debut}:00`, fin: `${v.date}T${v.fin}:00`,
    };
    try {
      if (form.dataset.id) {
        await api('PATCH', `${API}/${form.dataset.id}`, corps);
        info('Cours modifié.');
      } else {
        corps.repeter = Number(v.repeter || 1);
        const r = await api('POST', API, corps);
        info(r.nb > 1 ? `${r.nb} cours créés.` : 'Cours créé.');
      }
      derniereSalle = v.salle;
      dlg.close();
      charger();
    } catch (err) {
      document.getElementById('dlg-erreur').textContent = err.message;
    }
  });

  document.getElementById('dlg-annuler').addEventListener('click', () => dlg.close());
  document.getElementById('dlg-supprimer').addEventListener('click', async () => {
    if (!window.confirm('Supprimer ce cours ?')) return;
    try {
      await api('DELETE', `${API}/${form.dataset.id}`);
      dlg.close();
      info('Cours supprimé.');
      charger();
    } catch (err) {
      document.getElementById('dlg-erreur').textContent = err.message;
    }
  });

  document.getElementById('cal-nouveau').addEventListener('click', () => {
    const now = new Date();
    let jour = memeJour(debutSemaine(now), lundi) ? now : lundi;
    if (jour.getDay() === 0) jour = plusJours(jour, 1);
    const debut = aMinutes(jour, borner(aimanter(Math.ceil(minutesDe(now) / 60) * 60), 60, TOTAL - 120));
    ouvrir(null, debut, new Date(debut.getTime() + 2 * 3600e3));
  });
  }

  if (filtre) filtre.addEventListener('change', charger);
  document.getElementById('cal-prec').addEventListener('click', () => { lundi = plusJours(lundi, -7); charger(); });
  document.getElementById('cal-suiv').addEventListener('click', () => { lundi = plusJours(lundi, 7); charger(); });
  document.getElementById('cal-auj').addEventListener('click', () => { lundi = debutSemaine(new Date()); charger(); });
  charger();
  setInterval(() => { if (!(dlg && dlg.open) && !document.querySelector('.cal-cours.glisse, .cal-cours.fantome')) charger(); }, 60000);
})();

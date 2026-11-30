/* Empreinte depuis le site : envoie une demande au lecteur du Pi et suit son avancement.
   Utilisé pour enregistrer une empreinte (étudiants, enseignants, admin) et pour se connecter. */
const Empreinte = (() => {
  const CSRF = document.querySelector('meta[name="csrf"]').content;

  async function envoyer(url, corps) {
    const r = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
      body: JSON.stringify(corps || {}),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.erreur || 'Erreur du serveur, recharge la page.');
    return data;
  }

  /* options : base (ex. "/admin/api/empreinte"), corps, message(texte, classe), fin(etat) */
  function lancer({ base, corps, message, fin }) {
    let id = null, minuteur = null, fini = false;

    function terminer(etat) {
      fini = true;
      clearInterval(minuteur);
      fin(etat);
    }

    async function suivre() {
      try {
        const r = await fetch(`${base}/${id}`, { credentials: 'same-origin' });
        if (!(r.headers.get('Content-Type') || '').includes('json')) throw new Error('Session expirée : recharge la page.');
        const e = await r.json();
        if (fini) return;
        const classe = { ok: 'ok', connecte: 'ok', echec: 'ko', expire: 'ko', annule: 'ko' }[e.statut] || 'info';
        message(e.etape || '…', classe);
        if (!['attente', 'en_cours'].includes(e.statut)) terminer(e);
      } catch (err) {
        message(err.message, 'ko');
        terminer({ statut: 'echec' });
      }
    }

    message('Envoi de la demande au lecteur…', 'info');
    envoyer(base, corps).then(d => {
      id = d.id;
      suivre();
      minuteur = setInterval(suivre, 700);
    }).catch(err => { message(err.message, 'ko'); terminer({ statut: 'echec' }); });

    return {
      annuler() {
        if (fini) return;
        if (id !== null) envoyer(`${base}/${id}/annuler`).catch(() => {});
        message('Annulé.', 'ko');
        terminer({ statut: 'annule' });
      },
    };
  }

  /* Bouton qui lance une demande ; il devient « Annuler » pendant qu'elle tourne.
     options() est appelée à chaque clic : { base, corps, apres(etat) }. */
  function bouton(btn, zone, options) {
    const libelle = btn.textContent;
    let encours = null;
    btn.addEventListener('click', () => {
      if (encours) { encours.annuler(); return; }
      const opts = options();
      btn.textContent = 'Annuler';
      zone.hidden = false;
      encours = lancer({
        base: opts.base, corps: opts.corps,
        message(texte, classe) { zone.textContent = texte; zone.className = `empreinte-msg ${classe}`; },
        fin(etat) { encours = null; btn.textContent = libelle; opts.apres?.(etat); },
      });
    });
  }

  return { bouton };
})();

/* Boutons génériques : data-empreinte-api, data-corps (JSON), data-msg (id de la zone), data-recharger */
document.querySelectorAll('[data-empreinte-api]').forEach(btn => {
  Empreinte.bouton(btn, document.getElementById(btn.dataset.msg), () => ({
    base: btn.dataset.empreinteApi,
    corps: JSON.parse(btn.dataset.corps || '{}'),
    apres(e) { if (e.statut === 'ok' && btn.dataset.recharger) setTimeout(() => location.reload(), 1200); },
  }));
});

/* Page Étudiants : nouvel étudiant, la position obtenue remplit le champ du formulaire. */
(() => {
  const form = document.getElementById('form-ajout');
  if (!form) return;
  Empreinte.bouton(document.getElementById('btn-empreinte'), document.getElementById('msg-empreinte'), () => ({
    base: form.dataset.api, corps: {},
    apres(e) { if (e.statut === 'ok') form.elements.empreinte_id.value = e.position; },
  }));
})();

/* Page de connexion : l'identifiant (s'il est écrit) part avec la demande ; obligatoire pendant un cours. */
(() => {
  const btn = document.getElementById('btn-connexion-empreinte');
  if (!btn) return;
  const champ = document.querySelector('input[name="identifiant"]');
  Empreinte.bouton(btn, document.getElementById('msg-connexion-empreinte'), () => ({
    base: btn.dataset.api, corps: { identifiant: champ ? champ.value.trim() : '' },
    apres(e) { if (e.statut === 'connecte') location.href = e.redirection; },
  }));
})();

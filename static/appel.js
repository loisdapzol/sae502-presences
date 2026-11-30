/* Page d'appel en direct : interroge le serveur toutes les 2 secondes. */
(() => {
  const racine = document.getElementById('appel');
  const URL_ETAT = racine.dataset.etat;
  const CLASSES = { present: 'ok', retard: 'warn', absent: 'ko', justifie: 'info', non_pointe: 'neutre' };
  const $ = id => document.getElementById(id);
  let derniers = '';

  function badge(statut, libelle) {
    const b = document.createElement('span');
    b.className = `badge ${CLASSES[statut] || 'neutre'}`;
    b.textContent = libelle;
    return b;
  }

  function afficher(e) {
    const ban = $('banniere');
    if (!e.actif) {
      ban.className = 'appel-banniere ferme';
      ban.textContent = "L'appel est terminé.";
      $('form-fermer').hidden = true;
    } else if (!e.lecteur.connecte) {
      ban.className = 'appel-banniere alerte';
      ban.textContent = 'Appel ouvert, mais le lecteur ne répond pas.';
    } else if (e.controle) {
      ban.className = 'appel-banniere alerte';
      ban.textContent = `Contrôle de présence : reposez votre doigt sur le lecteur avant ${e.controle.fin}`;
    } else {
      ban.className = 'appel-banniere actif';
      ban.textContent = 'Posez votre doigt sur le lecteur';
    }
    const lec = $('lecteur');
    lec.className = 'lecteur-etat ' + (e.lecteur.connecte ? 'ok' : 'ko');
    $('lecteur-msg').textContent = `Lecteur d'empreintes : ${e.lecteur.message}` +
      (e.actif && e.ouvert_par ? ` · appel lancé par ${e.ouvert_par} à ${e.ouvert_le}` : '');

    const n = e.compteurs;
    $('n-present').textContent = n.present;
    $('n-retard').textContent = n.retard;
    $('n-attente').textContent = n.non_pointe + n.absent;
    $('n-justifie').textContent = n.justifie;

    const tbody = $('liste');
    tbody.replaceChildren(...e.lignes.map(l => {
      const tr = document.createElement('tr');
      const cells = [`${l.nom} ${l.prenom}`, l.groupe || '—', null, l.heure, l.controles || '—'];
      cells.forEach((v, i) => {
        const td = document.createElement('td');
        if (i === 2) td.append(badge(l.statut, l.libelle));
        else if (i === 4 && l.controles_manques > 0) td.append(badge('retard', `${v} (${l.controles_manques} manqué${l.controles_manques > 1 ? 's' : ''})`));
        else td.textContent = v;
        tr.append(td);
      });
      return tr;
    }));
    if (!e.lignes.length) tbody.innerHTML = '<tr><td colspan="5" class="aide">Aucun étudiant attendu pour ce cours.</td></tr>';

    const cle = JSON.stringify(e.evenements);
    if (cle !== derniers) {
      derniers = cle;
      const fil = $('fil');
      if (!e.evenements.length) {
        fil.innerHTML = '<li class="aide">Aucune lecture pour l\'instant.</li>';
      } else {
        fil.replaceChildren(...e.evenements.map((ev, i) => {
          const li = document.createElement('li');
          li.className = `fil-${ev.type}` + (i === 0 ? ' nouveau' : '');
          const h = document.createElement('span'); h.className = 'fil-h'; h.textContent = ev.heure;
          li.append(h, document.createTextNode(ev.message));
          return li;
        }));
      }
    }
  }

  async function actualiser() {
    try {
      const r = await fetch(URL_ETAT, { credentials: 'same-origin' });
      if (!(r.headers.get('Content-Type') || '').includes('json')) throw new Error('session');
      afficher(await r.json());
    } catch (err) {
      $('banniere').className = 'appel-banniere alerte';
      $('banniere').textContent = err.message === 'session' ? 'Session expirée : reconnecte-toi.' : 'Connexion au Pi perdue, nouvel essai…';
    }
  }

  actualiser();
  setInterval(actualiser, 2000);
})();

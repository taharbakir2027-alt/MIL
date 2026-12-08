{
  const $ = id => document.getElementById(id);
  const store = { get: k => { try { return localStorage.getItem(k); } catch { return null; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* stockage indisponible */ } } };
  const newId = () => Math.random().toString(36).slice(2, 12);
  let conv = sessionStorage.getItem("mil-conv") || newId();
  sessionStorage.setItem("mil-conv", conv);
  let files = [], me = { role: "membre", nom: "" };

  async function api(path, body) {
    const r = await fetch("/api/v1/" + path, { method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json", "X-MIL-Requete": "1" },
      body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { location.href = "/connexion"; throw new Error("session expirée"); }
    const d = await r.json().catch(() => ({ erreur: "réponse illisible du serveur" }));
    if (!r.ok) throw new Error(d.erreur || "erreur " + r.status);
    return d;
  }

  // ---------- rendu Markdown minimal et sûr : tout est échappé avant la mise en forme
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const inline = t => esc(t).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|[\s(])\*([^*\s][^*]*?)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>").replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/(https?:\/\/[^\s<)]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
  function md(text) {
    let html = "", list = "", code = null;
    const close = () => { if (list) { html += `</${list}>`; list = ""; } };
    for (const line of String(text).split("\n")) {
      if (line.trim().startsWith("```")) {
        if (code === null) { close(); code = []; } else { html += `<pre><code>${esc(code.join("\n"))}</code></pre>`; code = null; }
        continue;
      }
      if (code !== null) { code.push(line); continue; }
      const h = line.match(/^(#{1,4})\s+(.*)/), ul = line.match(/^(\s*)[-*]\s+(.*)/), ol = line.match(/^(\s*)\d+[.)]\s+(.*)/);
      if (h) { close(); const n = Math.min(h[1].length + 1, 4); html += `<h${n}>${inline(h[2])}</h${n}>`; }
      else if (ul || ol) { const m = ul || ol, t = ul ? "ul" : "ol"; if (list !== t) { close(); html += `<${t}>`; list = t; } html += `<li${m[1].length >= 2 ? ' class="sub"' : ""}>${inline(m[2])}</li>`; }
      else if (/^-{3,}\s*$/.test(line)) { close(); html += "<hr>"; }
      else if (line.trim()) { close(); html += `<p>${inline(line)}</p>`; }
      else close();
    }
    if (code !== null) html += `<pre><code>${esc(code.join("\n"))}</code></pre>`;
    close();
    return html;
  }

  // ---------- conversation
  function bubble(kind, label, tags = []) {
    $("empty")?.remove();
    const d = document.createElement("article");
    d.className = "msg " + kind;
    if (kind === "bot") {
      const w = document.createElement("div"); w.className = "who-line";
      const b = document.createElement("span"); b.className = "badge"; b.textContent = "MIL";
      w.append(b, document.createTextNode(label));
      tags.forEach(([t, cls]) => { const s = document.createElement("span"); s.className = "tag " + (cls || ""); s.textContent = t; w.append(s); });
      d.append(w);
    }
    const body = document.createElement("div"); d.append(body);
    $("thread").append(d); d.scrollIntoView({ behavior: "smooth", block: "end" });
    return body;
  }

  function feedback(container, expId) {
    const bar = document.createElement("div"); bar.className = "fb";
    const label = document.createElement("span"); label.textContent = "Cette réponse est-elle juste ?";
    const up = document.createElement("button"); up.className = "btn btn-soft btn-sm"; up.type = "button"; up.textContent = "Oui, juste";
    const down = document.createElement("button"); down.className = "btn btn-soft btn-sm"; down.type = "button"; down.textContent = "Non, corriger";
    up.onclick = async () => { try { label.textContent = (await api("avis", { conversation: conv, experience_id: expId, positif: true })).message; up.remove(); down.remove(); } catch (e) { label.textContent = e.message; } };
    down.onclick = () => {
      up.remove(); down.remove();
      label.textContent = "Quelle est la bonne information ? MIL en tirera une leçon.";
      const ta = document.createElement("textarea"); ta.rows = 2;
      const go = document.createElement("button"); go.className = "btn btn-primary btn-sm"; go.type = "button"; go.textContent = "Enregistrer la correction";
      go.onclick = async () => {
        if (!ta.value.trim()) return;
        go.disabled = true;
        try { const r = await api("avis", { conversation: conv, experience_id: expId, positif: false, correction: ta.value });
              label.textContent = r.message; ta.remove(); go.remove(); }
        catch (e) { label.textContent = e.message; go.disabled = false; }
      };
      bar.append(ta, go); ta.focus();
    };
    bar.append(label, up, down); container.parentNode.append(bar);
  }

  async function send(message) {
    const sent = files; files = []; showFiles();
    const u = bubble("user"); u.textContent = message + (sent.length ? "\n📎 " + sent.map(f => f.name).join(", ") : "");
    const body = bubble("bot", "analyse puis contrôle qualité…");
    body.innerHTML = '<span class="typing" aria-label="MIL réfléchit"><i></i><i></i><i></i></span>';
    $("send").disabled = true;
    try {
      const pieces = await Promise.all(sent.map(async f => ({ nom: f.name, donnees: await toBase64(f) })));
      const r = await api("chat", { conversation: conv, message, pieces });
      const line = body.previousSibling;
      line.lastChild.textContent = r.moteur === "secours" ? "moteur de secours" : r.moteur === "principal" ? "" : "indisponible";
      if (r.moteur === "secours") { const t = document.createElement("span"); t.className = "tag warn"; t.textContent = "secours"; line.append(t); }
      if (r.qualite?.relecture) { const t = document.createElement("span"); t.className = "tag"; t.textContent = r.qualite.verdict === "corrige" ? "corrigée après relecture" : "relue"; line.append(t); }
      body.className = "md";
      body.innerHTML = md((r.info ? "*(" + r.info + ")*\n\n" : "") + r.reponse);
      (r.appris || []).forEach(a => { const l = document.createElement("div"); l.className = "learned"; l.textContent = a; body.parentNode.append(l); });
      if (r.experience_id) feedback(body, r.experience_id);
    } catch (e) { body.textContent = "Échec : " + e.message; }
    $("send").disabled = false; $("q").focus(); status();
  }

  const toBase64 = f => new Promise((ok, ko) => { const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",")[1]); r.onerror = ko; r.readAsDataURL(f); });
  function showFiles() {
    $("files").replaceChildren(...files.map((f, i) => {
      const c = document.createElement("span"); c.className = "file"; c.textContent = f.name;
      const x = document.createElement("button"); x.type = "button"; x.textContent = "×"; x.title = "Retirer " + f.name;
      x.onclick = () => { files.splice(i, 1); showFiles(); }; c.append(x); return c;
    }));
  }

  // ---------- état, ton, compte
  async function status() {
    try {
      const s = await api("statut");
      const main = s.mode !== "secours" && s.serveur_principal;
      $("engine").textContent = main ? "Moteur principal" : "Moteur de secours";
      $("engine").className = "chip " + (main ? "on" : "off");
      $("queue").hidden = !s.file_attente; $("queue").textContent = s.file_attente + " en attente";
    } catch { $("engine").textContent = "Hors service"; $("engine").className = "chip off"; }
  }
  async function whoami() {
    me = await api("moi");
    $("avatar").textContent = (me.nom || "?").trim().slice(0, 1).toUpperCase();
    $("avatar").title = me.nom + " · " + me.role;
    document.querySelectorAll(".admin-only").forEach(el => { el.hidden = me.role !== "admin"; });
  }

  const presets = [...$("ton").options].map(o => o.value);
  const savedTone = store.get("mil-ton");
  if (savedTone) { if (!presets.includes(savedTone)) $("ton").add(new Option(savedTone, savedTone), 5); $("ton").value = savedTone; }
  async function applyTone(ton) { try { const r = await api("ton", { conversation: conv, ton }); const b = bubble("bot", "réglage"); b.textContent = "Ton : " + r.ton; } catch (e) { alert(e.message); } }
  $("ton").addEventListener("change", async () => {
    let ton = $("ton").value;
    if (ton === "__libre") {
      ton = (prompt("Décrivez le ton souhaité (ex. formel, pour un comité de direction) :") || "").trim();
      if (!ton) { $("ton").value = store.get("mil-ton") || "professionnel"; return; }
      $("ton").add(new Option(ton, ton), 5); $("ton").value = ton;
    }
    store.set("mil-ton", ton); applyTone(ton);
  });

  // ---------- panneau d'apprentissage
  function item(text, actions = []) {
    const li = document.createElement("li"); li.append(document.createTextNode(text));
    actions.forEach(([label, fn]) => { const b = document.createElement("button"); b.type = "button"; b.className = "link-btn"; b.textContent = label;
      b.onclick = async () => { try { await fn(); } catch (e) { alert(e.message); } loadLearning(); }; li.append(b); });
    return li;
  }
  async function loadLearning() {
    const d = await api("apprentissage"), st = d.stats, admin = me.role === "admin";
    $("stats").innerHTML = [[st.regles, "règles"], [st.lecons, "leçons"], [st.validees, "réponses validées"], [st.corrigees, "corrections"]]
      .map(([n, l]) => `<div class="stat"><b>${Number(n)}</b><span>${l}</span></div>`).join("");
    $("rules").replaceChildren(...(d.regles.length ? d.regles.map(r => item(`R${r.id} — ${r.texte}`, admin ? [["retirer", () => api("admin/oublier-regle", { id: r.id })]] : [])) : [item("Aucune règle.")]));
    $("pending").replaceChildren(...(d.proposees.length ? d.proposees.map(l => item(`L${l.id} [${l.type}] ${l.texte}`, admin ? [["valider", () => api("admin/lecon", { id: l.id, statut: "active" })], ["rejeter", () => api("admin/lecon", { id: l.id, statut: "archivee" })]] : [])) : [item("Aucune.")]));
    $("lessons").replaceChildren(...(d.lecons.length ? d.lecons.slice().reverse().map(l => item(`L${l.id} [${l.type}, ${l.origine}] ${l.texte}`, admin ? [["archiver", () => api("admin/lecon", { id: l.id, statut: "archivee" })]] : [])) : [item("Aucune leçon pour l'instant.")]));
    if (admin) {
      const u = await api("admin/utilisateurs");
      $("users").replaceChildren(...u.utilisateurs.map(x => {
        const etat = !x.actif ? "désactivé" : x.verrouille ? "verrouillé" : x.doit_changer ? "mot de passe à changer" : "actif";
        const acts = x.role === "admin" ? [] : [
          ["réinitialiser", async () => { const r = await api("admin/utilisateurs/reinitialiser", { identifiant: x.identifiant }); secret($("newUser"), r.message, r.mot_de_passe_temporaire); }],
          [x.actif ? "désactiver" : "réactiver", () => api("admin/utilisateurs/activer", { identifiant: x.identifiant, actif: !x.actif })]];
        return item(`${x.identifiant} — ${x.role}, ${etat}`, acts);
      }));
      const j = await api("admin/journal");
      $("journal").replaceChildren(...j.journal.slice(0, 40).map(e => item(`${new Date(e.ts * 1000).toLocaleString("fr-FR")} · ${e.acteur} · ${e.evenement}${e.detail ? " · " + e.detail : ""} (${e.ip})`)));
      const k = await api("admin/cles");
      $("keys").replaceChildren(...k.cles.map(c => item(`${c.prefixe}… — ${c.nom} (${c.role}${c.revoquee ? ", révoquée" : ""})`, c.revoquee ? [] : [["révoquer", () => api("admin/cles/revoquer", { id: c.id })]])));
    }
  }
  const note = msg => { const b = bubble("bot", "apprentissage"); b.textContent = msg; };
  $("learnBtn").onclick = () => { $("panel").hidden = !$("panel").hidden; if (!$("panel").hidden) loadLearning(); };
  $("closePanel").onclick = () => { $("panel").hidden = true; };
  $("teachBtn").onclick = async () => {
    const texte = $("teachText").value.trim(); if (!texte) return;
    try { note((await api("apprendre", { texte, titre: $("teachTitle").value })).message); $("teachText").value = $("teachTitle").value = ""; } catch (e) { note(e.message); }
  };
  $("docPick").onclick = () => $("docInput").click();
  $("docInput").onchange = () => { $("docName").textContent = $("docInput").files[0]?.name || "Aucun fichier choisi"; };
  $("docBtn").onclick = async () => {
    const f = $("docInput").files[0]; if (!f) { $("docName").textContent = "Choisissez d'abord un fichier."; return; }
    try { note((await api("documents", { nom: f.name, donnees: await toBase64(f) })).message); $("docInput").value = ""; $("docName").textContent = "Aucun fichier choisi"; } catch (e) { note(e.message); }
  };
  $("webBtn").onclick = async () => {
    const sujet = $("webTopic").value.trim(); if (!sujet) return;
    $("webBtn").disabled = true; note("Recherche en cours… (quelques minutes)");
    try { note((await api("apprendre-web", { sujet })).message); $("webTopic").value = ""; } catch (e) { note(e.message); }
    $("webBtn").disabled = false;
  };
  $("ruleBtn").onclick = async () => { const texte = $("ruleText").value.trim(); if (!texte) return;
    try { await api("admin/regle", { texte }); $("ruleText").value = ""; loadLearning(); } catch (e) { note(e.message); } };
  $("consolidateBtn").onclick = async () => { try { const r = await api("admin/consolider", {});
    note(`${r.fusions} fusion(s), ${r.archivees} leçon(s) archivée(s).` + (r.remarques?.length ? " " + r.remarques.join(" · ") : "")); loadLearning(); } catch (e) { note(e.message); } };
  function secret(where, message, value) {
    const p = document.createElement("p"); p.className = "help"; p.textContent = message;
    const box = document.createElement("div"); box.className = "keybox"; box.textContent = value;
    where.replaceChildren(p, box);
  }
  $("uBtn").onclick = async () => {
    const identifiant = $("uMail").value.trim(); if (!identifiant) return;
    try { const r = await api("admin/utilisateurs", { identifiant, nom: $("uName").value.trim() });
          secret($("newUser"), r.message, r.mot_de_passe_temporaire); $("uMail").value = $("uName").value = ""; loadLearning(); }
    catch (e) { note(e.message); }
  };
  $("pwBtn").onclick = async () => {
    try { const r = await api("mot-de-passe", { actuel: $("pwOld").value, nouveau: $("pwNew").value });
          note(r.message); setTimeout(() => { location.href = "/connexion"; }, 1500); }
    catch (e) { note(e.message); }
    $("pwOld").value = $("pwNew").value = "";
  };
  $("keyBtn").onclick = async () => {
    const nom = $("keyName").value.trim(); if (!nom) return;
    try {
      const r = await api("admin/cles", { nom });
      secret($("newKey"), r.message, r.cle); $("keyName").value = ""; loadLearning();
    } catch (e) { note(e.message); }
  };

  // ---------- événements
  $("f").addEventListener("submit", e => { e.preventDefault(); const m = $("q").value.trim(); if (!m) return; $("q").value = ""; send(m); });
  $("q").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("f").requestSubmit(); } });
  $("attach").onclick = () => $("fileInput").click();
  $("fileInput").onchange = () => { files.push(...$("fileInput").files); $("fileInput").value = ""; showFiles(); };
  document.querySelectorAll("[data-q]").forEach(b => b.addEventListener("click", () => { $("q").value = b.dataset.q; $("q").focus(); }));
  $("newConv").onclick = () => { conv = newId(); sessionStorage.setItem("mil-conv", conv); location.reload(); };
  $("logout").onclick = async () => { await fetch("/deconnexion", { method: "POST", headers: { "X-MIL-Requete": "1" } }); location.href = "/connexion"; };
  whoami().catch(() => {}); status(); setInterval(status, 30000);
}

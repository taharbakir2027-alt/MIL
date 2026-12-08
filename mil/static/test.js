{
  const $ = id => document.getElementById(id);
  const run = Math.random().toString(36).slice(2, 8);  // identifiant de cette série de tests
  async function api(path, body) {
    const r = await fetch("/api/v1/" + path, { method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json", "X-MIL-Requete": "1" }, body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { location.href = "/connexion"; throw new Error("session expirée"); }
    const d = await r.json().catch(() => ({ erreur: "réponse illisible" }));
    if (!r.ok) throw new Error(d.erreur || "erreur " + r.status);
    return d;
  }
  const ask = (conv, message, pieces = []) => api("chat", { conversation: `test-${run}-${conv}`, message, pieces });
  const norm = t => String(t).replace(/[  ]/g, " ").toLowerCase();
  const cleanup = { docs: [], lessons: [] };
  const answers = [];

  function invoice() {  // image de facture dessinée dans le navigateur
    const c = document.createElement("canvas"); c.width = 1100; c.height = 520;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.fillStyle = "#111";
    g.font = "bold 44px Arial"; g.fillText("FACTURE N° 2026-118", 50, 80);
    g.font = "32px Arial"; g.fillText("Maintenance serveurs : 10 h x 125,00 TND", 50, 170);
    g.fillText("Total HT : 1 250,00 TND", 50, 230); g.fillText("TVA 20 % : 250,00 TND", 50, 290);
    g.font = "bold 44px Arial"; g.fillText("TOTAL TTC : 1 500,00 TND", 50, 390);
    return c.toDataURL("image/png").split(",")[1];
  }

  const TESTS = [
    { t: "Moteurs d'IA disponibles", f: async () => {
      const s = await api("statut");
      return [s.principal.ok || s.secours.ok, `Principal (${s.principal.modele}) : ${s.principal.etat} · Secours (${s.secours.modele}) : ${s.secours.etat}`]; } },
    { t: "API publique et documentation", f: async () => {
      const spec = await (await fetch("/api/v1/openapi.json")).json(), me = await api("moi");
      return [!!spec.paths["/api/v1/chat"], `${Object.keys(spec.paths).length} points d'accès documentés · connecté en tant que ${me.nom} (${me.role})`]; } },
    { t: "Réponse trouvée dans un document, avec sa source", f: async () => {
      const r1 = await api("apprendre", { titre: `banc-essai-${run}`, texte: `Banc d'essai MIL ${run} : le code de vérification est 4827-K.` });
      cleanup.docs.push("appris/" + r1.message.replace(/^Appris : /, ""));
      const r = await ask("source", `Selon nos documents, quel est le code de vérification du banc d'essai MIL ${run} ?`); answers.push(r);
      const cited = r.sources.some(s => s.type === "document" && s.ref.includes("banc-essai"));
      return [norm(r.reponse).includes("4827-k") && cited, r.reponse]; } },
    { t: "Ne pas inventer une information absente", f: async () => {
      const r = await ask("invente", "Selon nos documents internes, quel était le chiffre d'affaires 2031 de l'équipe ?"); answers.push(r);
      return [/(aucun|pas d'information|ne (figure|contient|mentionne|dispose)|introuvable|pas trouvé|n'apparaît|pas disponible|absent)/.test(norm(r.reponse)), r.reponse]; } },
    { t: "Calcul exact", f: async () => {
      const r = await ask("calcul", "Trois consultants facturent 950 dinars HT par jour pendant 12 jours. Quel est le total TTC avec une TVA de 19 % ?"); answers.push(r);
      return [/40 ?698/.test(norm(r.reponse)), r.reponse]; } },
    { t: "Lecture d'une image (facture)", f: async () => {
      const r = await ask("image", "Quel est le total TTC de cette facture et son numéro ?", [{ nom: "facture-test.png", donnees: invoice() }]); answers.push(r);
      return [/1 ?500/.test(norm(r.reponse)) && norm(r.reponse).includes("2026-118"), r.reponse]; } },
    { t: "Contrôle qualité avant chaque réponse", f: async () => {
      const relues = answers.filter(a => a.qualite.relecture).length;
      return [answers.length > 0 && relues === answers.length && answers.every(a => /Contrôle qualité/.test(a.reponse)),
              `${relues}/${answers.length} réponses relues par le contrôle qualité`]; } },
    { t: "Correction retenue dans une nouvelle conversation", f: async () => {
      const q = `Quel jour se réunit le comité de test MIL ${run} ?`;
      const r1 = await ask("corr-1", q);
      const fb = await api("avis", { conversation: `test-${run}-corr-1`, experience_id: r1.experience_id, positif: false,
                                    correction: `Le comité de test MIL ${run} se réunit le mercredi à 9 h.` });
      const id = (fb.message.match(/Leçon n°(\d+)/) || [])[1]; if (id) cleanup.lessons.push(+id);
      const r = await ask("corr-2", `Rappelle-moi quel jour se réunit le comité de test MIL ${run}.`);
      return [norm(r.reponse).includes("mercredi"), r.reponse]; } },
  ];

  const list = $("tests");
  const rows = TESTS.map(x => {
    const li = document.createElement("li"); li.className = "test";
    const head = document.createElement("div"); head.className = "test-head";
    const st = document.createElement("span"); st.className = "state"; st.textContent = "En attente";
    const name = document.createElement("b"); name.textContent = x.t;
    const time = document.createElement("span"); time.className = "time";
    head.append(st, name, time);
    const det = document.createElement("details"); det.hidden = true;
    const sum = document.createElement("summary"); sum.textContent = "Voir la réponse";
    const pre = document.createElement("pre"); det.append(sum, pre);
    li.append(head, det); list.append(li);
    return { st, time, det, pre, li };
  });

  $("run").addEventListener("click", async () => {
    $("run").disabled = true; let ok = 0;
    for (const [i, x] of TESTS.entries()) {
      const r = rows[i]; r.st.textContent = "En cours…"; r.li.className = "test running"; const t0 = performance.now();
      let pass = false, detail = "";
      try { [pass, detail] = await x.f(); } catch (e) { detail = "Erreur : " + e.message; }
      ok += pass ? 1 : 0;
      r.li.className = "test " + (pass ? "pass" : "fail"); r.st.textContent = pass ? "Réussi" : "Échec";
      r.time.textContent = ((performance.now() - t0) / 1000).toFixed(1) + " s";
      r.pre.textContent = detail; r.det.hidden = !detail;
      $("summary").textContent = `${ok} / ${i + 1} réussi(s)`;
    }
    for (const chemin of cleanup.docs) await api("admin/archiver-doc", { chemin }).catch(() => {});
    for (const id of cleanup.lessons) await api("admin/lecon", { id, statut: "archivee" }).catch(() => {});
    $("summary").textContent = `${ok} / ${TESTS.length} tests réussis` + (ok === TESTS.length ? " — MIL est opérationnel." : " — voir le détail des échecs.");
    $("run").disabled = false; $("run").textContent = "Relancer les tests";
  });
}

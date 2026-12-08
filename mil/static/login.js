{
  const $ = id => document.getElementById(id);
  const steps = ["step-password", "step-code", "step-change"];
  let ident = "";
  const show = id => { steps.forEach(s => { $(s).hidden = s !== id; }); $(id).querySelector("input")?.focus(); };
  const error = msg => { $("info").hidden = true; $("error").textContent = msg; $("error").hidden = !msg; };
  const info = msg => { $("error").hidden = true; $("info").textContent = msg; $("info").hidden = !msg; };

  async function post(path, body) {
    const r = await fetch(path, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-MIL-Requete": "1" }, body: JSON.stringify(body || {}) });
    const d = await r.json().catch(() => ({ erreur: "réponse illisible du serveur" }));
    if (!r.ok) throw new Error(d.erreur || "erreur " + r.status);
    return d;
  }
  function next(d) {
    if (d.etape === "fini") { location.href = "/"; return; }
    if (d.etape === "code") { $("email").textContent = d.email || ""; show("step-code"); info(""); return; }
    if (d.etape === "changer") { show("step-change"); info("Code vérifié."); }
  }
  async function guarded(form, fn) {
    const btn = form.querySelector("button[type=submit]"), label = btn.textContent;
    btn.disabled = true; btn.textContent = "Vérification…";
    try { await fn(); } catch (e) { error(e.message); if (/recommencez/.test(e.message)) show("step-password"); }
    btn.disabled = false; btn.textContent = label;
  }

  document.querySelectorAll("[data-toggle]").forEach(b => b.addEventListener("click", () => {
    const f = $(b.dataset.toggle), visible = f.type === "password";
    f.type = visible ? "text" : "password"; b.textContent = visible ? "Masquer" : "Afficher";
  }));
  document.querySelectorAll("[data-restart]").forEach(b => b.addEventListener("click", () => { error(""); show("step-password"); }));

  $("step-password").addEventListener("submit", e => { e.preventDefault(); error("");
    ident = $("identifiant").value.trim();
    if (!ident || !$("mot_de_passe").value) return error("Saisissez votre adresse e-mail et votre mot de passe.");
    guarded($("step-password"), async () => { const d = await post("/connexion", { identifiant: ident, mot_de_passe: $("mot_de_passe").value });
      $("mot_de_passe").value = ""; next(d); });
  });
  $("code").addEventListener("input", () => { $("code").value = $("code").value.replace(/\D/g, ""); });
  $("step-code").addEventListener("submit", e => { e.preventDefault(); error("");
    if ($("code").value.length < 6) return error("Saisissez le code reçu (6 chiffres ou plus).");
    guarded($("step-code"), async () => { const d = await post("/verification", { code: $("code").value }); $("code").value = ""; next(d); });
  });
  $("resend").addEventListener("click", async () => { try { info((await post("/verification/renvoyer")).message); } catch (e) { error(e.message); } });

  const rules = {
    len: v => v.length >= 12,
    classes: v => [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter(r => r.test(v)).length >= 3,
    ident: v => {  // même règle que le serveur : ponctuation ignorée, parties de 4+ caractères, identifiant entier de 3+
      const local = ident.split("@")[0].toLowerCase(), alnum = v.toLowerCase().replace(/[^a-z0-9]/g, "");
      const joined = local.replace(/[^a-z0-9]/g, "");
      const parts = local.split(/[^a-z0-9]+/).filter(p => p.length >= 4).concat(joined.length >= 3 ? [joined] : []);
      return !parts.some(p => alnum.includes(p));
    },
  };
  $("nouveau").addEventListener("input", () => {
    document.querySelectorAll("#rules li").forEach(li => li.classList.toggle("ok", rules[li.dataset.rule]($("nouveau").value)));
  });
  $("step-change").addEventListener("submit", e => { e.preventDefault(); error("");
    if ($("nouveau").value !== $("confirmation").value) return error("Les deux mots de passe ne sont pas identiques.");
    guarded($("step-change"), async () => next(await post("/changer-mot-de-passe", { nouveau: $("nouveau").value, confirmation: $("confirmation").value })));
  });
}

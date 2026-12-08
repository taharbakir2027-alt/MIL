{
  const $ = id => document.getElementById(id);
  const example = schema => {
    if (!schema) return null;
    if (schema.example !== undefined) return schema.example;
    if (schema.type === "object") {
      const o = {};
      for (const [k, v] of Object.entries(schema.properties || {})) o[k] = example(v);
      return o;
    }
    if (schema.type === "array") return [example(schema.items)];
    if (schema.enum) return schema.enum[0];
    return { string: "…", integer: 0, boolean: true, number: 0 }[schema.type] ?? null;
  };
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  fetch("/api/v1/openapi.json").then(r => r.json()).then(spec => {
    $("version").textContent = "Version " + spec.info.version;
    $("intro").textContent = spec.info.description.replace(/`/g, "");
    $("curl").textContent = `curl -X POST ${location.origin}/api/v1/chat \\\n  -H "Authorization: Bearer mil_VOTRE_CLE" -H "Content-Type: application/json" \\\n  -d '{"conversation": "demo-1", "message": "Bonjour MIL"}'`;
    for (const [path, ops] of Object.entries(spec.paths)) {
      for (const [method, op] of Object.entries(ops)) {
        const d = el("details", "endpoint"), s = el("summary");
        s.append(el("span", "method " + method, method.toUpperCase()), el("span", "path", path), el("span", "", op.summary));
        if (op.description.includes("admin")) s.append(el("span", "admin-tag", "admin"));
        const body = el("div", "body");
        body.append(el("p", "", op.description.replace(/\*\*/g, "")));
        const req = op.requestBody?.content["application/json"];
        if (req) { body.append(el("h3", "", "Corps de la requête")); body.append(el("pre", "", JSON.stringify(req.example ?? example(req.schema), null, 2))); }
        body.append(el("h3", "", "Réponse"));
        body.append(el("pre", "", JSON.stringify(example(op.responses["200"].content["application/json"].schema), null, 2)));
        d.append(s, body); $("endpoints").append(d);
      }
    }
  });
}

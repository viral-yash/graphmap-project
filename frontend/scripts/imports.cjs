// Parse source supplied by the scanner. Never load project modules or tsconfig plugins.
const ts = require("typescript");
const sources = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const refs = [];
for (const [path, text] of Object.entries(sources)) {
  const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest);
  function visit(node) {
    let spec;
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      spec = node.moduleSpecifier;
    } else if (ts.isCallExpression(node) &&
        (node.expression.kind === ts.SyntaxKind.ImportKeyword ||
         (ts.isIdentifier(node.expression) && node.expression.text === "require"))) {
      spec = node.arguments[0];
    }
    if (spec && ts.isStringLiteral(spec) && /^\.\.?\//.test(spec.text)) {
      refs.push([path, spec.text]);
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
}
process.stdout.write(JSON.stringify(refs));

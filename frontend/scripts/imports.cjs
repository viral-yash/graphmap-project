// Supply a memory-only compiler host. Never load project modules or tsconfig plugins.
const ts = require("typescript");
const sources = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const options = { noLib: true, types: [], allowJs: true, jsx: ts.JsxEmit.Preserve,
  moduleResolution: ts.ModuleResolutionKind.NodeJs };
const host = {
  fileExists: p => Object.hasOwn(sources, p),
  readFile: p => sources[p],
  getSourceFile: p => Object.hasOwn(sources, p)
    ? ts.createSourceFile(p, sources[p], ts.ScriptTarget.Latest, true) : undefined,
  getCurrentDirectory: () => "", getCanonicalFileName: p => p,
  getDefaultLibFileName: () => "lib.d.ts", useCaseSensitiveFileNames: () => true,
  getNewLine: () => "\n", writeFile() {},
};
const program = ts.createProgram(Object.keys(sources), options, host);
const checker = program.getTypeChecker();
const refs = [], calls = [], http = [], definitions = [];

function definition(node) {
  if (ts.isMethodDeclaration(node) && node.body && ts.isIdentifier(node.name) &&
      ts.isClassDeclaration(node.parent) && node.parent.name && ts.isSourceFile(node.parent.parent))
    return node.parent.name.text + "." + node.name.text;
  if (ts.isFunctionDeclaration(node) && node.name && ts.isSourceFile(node.parent))
    return node.name.text;
  if ((ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
      ts.isVariableDeclaration(node.parent) && ts.isIdentifier(node.parent.name) &&
      ts.isSourceFile(node.parent.parent.parent.parent)) return node.parent.name.text;
}

function request(node) {
  const [url, init] = node.arguments;
  if (!url) return;
  let path;
  if (ts.isStringLiteralLike(url)) path = url.text;
  else if (ts.isTemplateExpression(url)) {
    path = url.head.text;
    for (const span of url.templateSpans) {
      if (/[?#]/.test(path)) break;
      // Each expression must fill exactly one complete path segment.
      if (!path.endsWith("/") || !/^(?:[/?#]|$)/.test(span.literal.text)) return;
      path += "{}" + span.literal.text;
    }
  }
  if (!path || !/^\/(?!\/)/.test(path)) return;
  let verb;
  if (ts.isIdentifier(node.expression) && node.expression.text === "fetch") {
    if (!init) verb = "GET";
    else if (ts.isObjectLiteralExpression(init) && init.properties.every(ts.isPropertyAssignment)) {
      const method = init.properties.find(p => p.name.getText() === "method" || p.name.text === "method");
      if (method && ts.isStringLiteral(method.initializer)) verb = method.initializer.text;
      else if (!method && !init.properties.some(p => ts.isComputedPropertyName(p.name))) verb = "GET";
    }
  } else if (ts.isPropertyAccessExpression(node.expression) &&
             node.expression.expression.getText() === "axios") verb = node.expression.name.text;
  if (verb && /^(get|post|put|patch|delete)$/i.test(verb))
    return verb.toUpperCase() + " " + path.split(/[?#]/)[0];
}

for (const file of program.getSourceFiles()) {
  const path = file.fileName;
  function visit(node, owner) {
    if (ts.isFunctionLike(node)) {
      owner = definition(node);
      if (owner) definitions.push([path, owner, file.getLineAndCharacterOfPosition(node.getStart()).line + 1]);
    }
    let spec;
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      spec = node.moduleSpecifier;
    } else if (ts.isCallExpression(node)) {
      if (node.expression.kind === ts.SyntaxKind.ImportKeyword ||
          (ts.isIdentifier(node.expression) && node.expression.text === "require"))
        spec = node.arguments[0];
      if (owner) {
        const route = request(node);
        if (route) http.push([path, owner, route]);
        let symbol = checker.getSymbolAtLocation(node.expression);
        if (symbol && (symbol.flags & ts.SymbolFlags.Alias)) symbol = checker.getAliasedSymbol(symbol);
        const decl = symbol?.valueDeclaration;
        const target = decl && definition(ts.isVariableDeclaration(decl) && decl.initializer ? decl.initializer : decl);
        if (target) calls.push([path, owner, decl.getSourceFile().fileName, target]);
      }
    }
    if (spec && ts.isStringLiteral(spec) && /^\.\.?\//.test(spec.text)) refs.push([path, spec.text]);
    ts.forEachChild(node, child => visit(child, owner));
  }
  visit(file);
}
process.stdout.write(JSON.stringify({refs, calls, http, definitions}));

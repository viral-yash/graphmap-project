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
  if ((ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
      ts.isCallExpression(node.parent) && hook(node.parent) === "useCallback" &&
      ts.isVariableDeclaration(node.parent.parent) && ts.isIdentifier(node.parent.parent.name) &&
      ts.isSourceFile(node.parent.parent.parent.parent.parent)) return node.parent.parent.name.text;
  if (ts.isMethodDeclaration(node) && node.body && ts.isIdentifier(node.name) &&
      ts.isClassDeclaration(node.parent) && node.parent.name && ts.isSourceFile(node.parent.parent))
    return node.parent.name.text + "." + node.name.text;
  if (ts.isFunctionDeclaration(node) && node.name && ts.isSourceFile(node.parent))
    return node.name.text;
  if ((ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
      ts.isVariableDeclaration(node.parent) && ts.isIdentifier(node.parent.name) &&
      ts.isSourceFile(node.parent.parent.parent.parent)) return node.parent.name.text;
}

// Follow statically bound functions and const interface values with concrete initializers.
function resolved(expr) {
  let symbol = checker.getSymbolAtLocation(expr);
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  return symbol?.valueDeclaration;
}

function callTarget(expr) {
  let decl = resolved(expr);
  if (decl && ts.isMethodSignature(decl) && ts.isPropertyAccessExpression(expr)) {
    const value = resolved(expr.expression);
    if (!value || !ts.isVariableDeclaration(value) || !value.initializer ||
        !(value.parent.flags & ts.NodeFlags.Const)) return;
    decl = checker.getTypeAtLocation(value.initializer).getProperty(expr.name.text)?.valueDeclaration;
  }
  if (decl && ts.isVariableDeclaration(decl)) {
    decl = decl.initializer;
    if (decl && ts.isCallExpression(decl) && hook(decl) === "useCallback") decl = decl.arguments[0];
  }
  return decl;
}

function hook(call) {
  return call.expression.getText().replace(/^React\./, "");
}

function recordCall(path, owner, expr) {
  const decl = callTarget(expr);
  const name = decl && definition(decl);
  if (name) calls.push([path, owner, decl.getSourceFile().fileName, name]);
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
      const enclosing = owner;
      owner = definition(node);
      if (!owner && enclosing && (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
          ts.isCallExpression(node.parent) && node.parent.arguments[0] === node &&
          ["useEffect", "useMemo", "useCallback", "useLayoutEffect"].includes(hook(node.parent))) {
        owner = enclosing;
      } else if (owner) definitions.push([path, owner, file.getLineAndCharacterOfPosition(node.getStart()).line + 1]);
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
        recordCall(path, owner, node.expression);
        if (["useEffect", "useMemo", "useLayoutEffect"].includes(hook(node)) && node.arguments.length)
          recordCall(path, owner, node.arguments[0]);
      }
    }
    if (owner && ts.isJsxAttribute(node) && /^on[A-Z]/.test(node.name.getText()) &&
        node.initializer && ts.isJsxExpression(node.initializer) && node.initializer.expression)
      recordCall(path, owner, node.initializer.expression);
    if (spec && ts.isStringLiteral(spec) && /^\.\.?\//.test(spec.text)) refs.push([path, spec.text]);
    ts.forEachChild(node, child => visit(child, owner));
  }
  visit(file);
}
process.stdout.write(JSON.stringify({refs, calls, http, definitions}));

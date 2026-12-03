export const $ = id => document.getElementById(id);

export function node(tag, value, cls) {
  const element = document.createElement(tag);
  if (value != null) element.textContent = value;
  if (cls) element.className = cls;
  return element;
}

export function action(text, handler, cls = 'tiny') {
  const button = node('button', text, cls);
  button.type = 'button';
  button.addEventListener('click', handler);
  return button;
}

export function table(headers, rows, empty) {
  if (!rows.length) return node('p', empty, 'none');
  const output = node('table');
  const head = output.createTHead().insertRow();
  for (const name of headers) {
    const th = node('th', name);
    th.scope = 'col';
    head.append(th);
  }
  const body = output.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
  return output;
}

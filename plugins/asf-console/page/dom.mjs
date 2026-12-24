/** Building elements and bringing the page up to date without replacing what did not change. */

/** An element with properties (`class`, `on…` handlers, `data-…`) and children; text is never read as HTML. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name in node) node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const keyOf = (node) => node.dataset?.key;

/**
 * Makes the children of `box` look like `children`. Elements with the same `data-key` stay the same elements with
 * their handlers, so a handler may depend on its key only. Focus, scroll and a selection in what stays survive.
 * Returns false when the focused element is gone.
 */
export function update(box, children) {
  const focus = box.contains(document.activeElement) ? document.activeElement : null;
  match(box, children.filter(Boolean));
  if (!focus || document.activeElement === focus) return true;
  if (!focus.isConnected) return false;
  focus.focus({ preventScroll: true });
  return true;
}

function match(box, children) {
  const keyed = new Map([...box.children].filter(keyOf).map((node) => [keyOf(node), node]));
  let at = box.firstChild;
  for (const child of children) {
    const same = keyOf(child) ? keyed.get(keyOf(child)) : at;
    if (!same || same.nodeName !== child.nodeName || keyOf(same) !== keyOf(child)) {
      box.insertBefore(child, at);
    } else {
      if (same === at) at = at.nextSibling;
      else box.insertBefore(same, at);
      if (!same.isEqualNode(child)) become(same, child);
    }
  }
  while (at) {
    const next = at.nextSibling;
    at.remove();
    at = next;
  }
}

function become(node, wanted) {
  if (node.nodeType === Node.TEXT_NODE) {
    node.data = wanted.data;
    return;
  }
  for (const { name } of [...node.attributes]) if (!wanted.hasAttribute(name)) node.removeAttribute(name);
  for (const { name, value } of wanted.attributes) if (node.getAttribute(name) !== value) node.setAttribute(name, value);
  match(node, [...wanted.childNodes]);
}

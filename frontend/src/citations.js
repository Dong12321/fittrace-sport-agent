const fragmentPattern = /(?:BA|BB|FT)-\d{3}(?:::\d{1,4})?/g;

export const documentTitle = item => item.parent_title || (item.title || '').split(' / ')[0];

export function sourceDocuments(items = []) {
  const seen = new Set();
  return items.filter(item => {
    const id = item.parent_id || item.id?.split('::')[0] || documentTitle(item);
    if (!id || seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

export function citationText(text = '', evidence = []) {
  const titles = new Map();
  for (const item of evidence) {
    const title = documentTitle(item);
    if (title) {
      titles.set(item.id, title);
      titles.set(item.parent_id || item.id?.split('::')[0], title);
    }
  }
  const reference = ids => {
    const names = [...new Set(ids.map(id => titles.get(id) || titles.get(id.split('::')[0])).filter(Boolean))];
    return names.length ? `（参考${names.map(name => `《${name}》`).join('、')}）` : '';
  };
  return String(text)
    .replace(/\[[^\]\n]*\]|【[^】\n]*】/g, bracket => {
      const ids = bracket.match(fragmentPattern);
      return ids ? reference(ids) : bracket;
    })
    .replace(fragmentPattern, id => reference([id]));
}

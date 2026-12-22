// Convert simple pipe tables to labelled rows that fit a narrow screen.
function readingLines(answer) {
  const lines = String(answer || '').split(/\r?\n/);
  const cells = line => /^\s*\|.*\|\s*$/.test(line || '') ?
    line.trim().slice(1, -1).split('|').map(value => value.trim()) : [];
  const output = [];
  for (let i = 0; i < lines.length; i++) {
    const headers = cells(lines[i]), rule = cells(lines[i+1]);
    if (headers.length >= 2 && headers.length === rule.length &&
        rule.every(v => /^:?-{3,}:?$/.test(v)) && cells(lines[i+2]).length === headers.length) {
      i++;
      while (cells(lines[i+1]).length === headers.length) {
        const values = cells(lines[++i]);
        output.push('### ' + headers[0] + ' · ' + values[0]);
        for (let n=1; n<headers.length; n++) output.push(headers[n] + '　' + values[n]);
      }
    } else output.push(lines[i]);
  }
  return output;
}

export { readingLines };

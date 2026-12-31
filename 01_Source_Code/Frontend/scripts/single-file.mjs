// Inlines the demo build into one HTML file that opens directly in a browser.
import { readdirSync, readFileSync, writeFileSync } from 'node:fs'

const dir = 'dist-demo/assets'
const read = ext => readdirSync(dir).filter(f => f.endsWith(ext)).map(f => readFileSync(`${dir}/${f}`, 'utf8')).join('\n')
const js = read('.js').replace(/<\/script/gi, '<\\/script')
writeFileSync('../demo.html', `<!doctype html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>LokSphere Grievance Demo</title><style>${read('.css')}</style></head>
<body><div id="root"></div><script type="module">${js}</script></body></html>
`)
console.log('demo.html written')
// Same page without the document tags, for hosts that add their own.
writeFileSync('dist-demo/artifact.html', `<title>LokSphere Grievance Demo</title>
<style>${read('.css')}</style>
<div id="root"></div><script type="module">${js}</script>
`)

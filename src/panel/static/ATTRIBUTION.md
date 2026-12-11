# Atribución de recursos estáticos del panel

Los recursos de esta carpeta son código propio del proyecto y se sirven localmente desde
`/static/`. No se descarga nada de un CDN y no se vendoriza ninguna biblioteca de terceros:
la política `Content-Security-Policy: default-src 'self'` bloquea cualquier origen externo.

| Archivo | Origen | Licencia | SHA-256 |
| :--- | :--- | :--- | :--- |
| `panel.js` | Propio (controlador de formularios con CSRF de doble envío y refresco por SSE) | Misma del repositorio | `e93615f52000eddba4ea2de57db62bb8eb8eee16bb9074d13a4e713f254ec9eb` |
| `panel.css` | Propio (estilos del panel, sin estilos en línea) | Misma del repositorio | `f83a707d574a2b6ff19f489756846a4f36f691bf2cf237f9a51a996a6304a21e` |

La variante A-lite sustituye HTMX y su extensión SSE por `panel.js` (`fetch` + `EventSource`
nativos del navegador). Si en el futuro se vendoriza HTMX, anota aquí su versión y su SHA-256.

# data/
- `raw/` — respuestas tal cual llegan de las APIs (no se suben a git).
- `processed/` — datos limpios en el esquema común (no se suben a git).
- `knowledge_base/` — documentos fuente del RAG (manuales, protocolos). Indicar origen y licencia de cada uno.
- `vectorstore/` — índice generado a partir de knowledge_base (no se sube; se regenera con un script).

# Bestanden en diagrammen

- **Upload** naar `/workspace/uploads` (max 25 MB), ook door plakken/slepen in het berichtvak.
- **Bestanden-pagina**: boom van `/workspace` met worktrees (`app/api/tree.py`, `app/api/files.py`); *Nieuw diagram* en *Bewerken*.
- **draw.io-editor**: zelf gehost (`drawio`-service achter caddy op `/drawio/`). Een `.drawio`-link in de chat opent de editor. Opslaan schrijft de `.drawio` en een `.png` met dezelfde naam. Heeft een bot het bestand intussen gewijzigd (ETag), dan vraagt de editor of je wilt overschrijven. Lokaal zonder caddy is de editor er niet.
- **Afspraak voor bots**: diagrammen als ongecomprimeerde `.drawio` met een PNG ernaast; lees het bestand opnieuw vlak voor een wijziging. Zie [../diagrams/README.md](../diagrams/README.md).

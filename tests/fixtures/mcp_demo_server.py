"""Petit serveur MCP de démonstration (application de tickets) utilisé par les tests."""
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

srv = MCPServer("tickets")


@srv.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lire_ticket(numero: int) -> str:
    """Lit un ticket du support."""
    return f"Ticket {numero} : imprimante du 2e étage en panne (priorité haute)"


@srv.tool()
def creer_ticket(titre: str) -> str:
    """Crée un ticket (action d'écriture)."""
    return f"Ticket créé : {titre}"


if __name__ == "__main__":
    srv.run()

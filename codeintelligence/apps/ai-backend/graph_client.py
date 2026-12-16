import os

from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()


class GraphDBClient:
    """Neo4j wrapper with one shared driver. Stores Repository -> File nodes and File -[:IMPORTS]-> File edges."""

    def __init__(self):
        self.uri = os.getenv("NEO4J_URI")
        self.auth = (os.getenv("NEO4J_USER"), os.getenv("NEO4J_PASSWORD"))
        self._driver = None

    @property
    def driver(self):
        if self._driver is None:
            self._driver = GraphDatabase.driver(
                self.uri, auth=self.auth, max_connection_lifetime=240, liveness_check_timeout=30
            )
        return self._driver

    def close(self):
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def delete_repository(self, repo_id):
        with self.driver.session() as session:
            session.run("MATCH (f:File {repo_id: $id}) DETACH DELETE f", id=repo_id)
            session.run("MATCH (r:Repository {id: $id}) DETACH DELETE r", id=repo_id)

    def replace_repository(self, repo_id, paths: list, edges: list):
        """Atomically-ish rebuild a repository's graph: files, containment, and import edges."""
        self.delete_repository(repo_id)
        with self.driver.session() as session:
            session.run("MERGE (r:Repository {id: $id})", id=repo_id)
            for start in range(0, len(paths), 500):
                session.run(
                    "UNWIND $paths AS p MATCH (r:Repository {id: $id}) "
                    "CREATE (f:File {path: p, repo_id: $id}) CREATE (r)-[:CONTAINS_FILE]->(f)",
                    id=repo_id, paths=paths[start : start + 500],
                )
            for start in range(0, len(edges), 500):
                session.run(
                    "UNWIND $edges AS e MATCH (a:File {path: e.src, repo_id: $id}), (b:File {path: e.dst, repo_id: $id}) "
                    "MERGE (a)-[:IMPORTS]->(b)",
                    id=repo_id, edges=edges[start : start + 500],
                )

    def neighbors(self, repo_id, paths: list, limit=8) -> dict:
        """For each path: the files it imports and the files that import it (one hop)."""
        if not paths:
            return {}
        query = (
            "MATCH (f:File {repo_id: $id}) WHERE f.path IN $paths "
            "OPTIONAL MATCH (f)-[:IMPORTS]->(out:File) "
            "OPTIONAL MATCH (inn:File)-[:IMPORTS]->(f) "
            "RETURN f.path AS path, collect(DISTINCT out.path)[..$limit] AS imports, "
            "collect(DISTINCT inn.path)[..$limit] AS imported_by"
        )
        with self.driver.session() as session:
            rows = session.run(query, id=repo_id, paths=paths, limit=limit)
            return {r["path"]: {"imports": r["imports"], "imported_by": r["imported_by"]} for r in rows}

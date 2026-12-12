"""Integración opcional con Unity 6000.4.3f1 en un proyecto temporal independiente."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from PIL import Image, ImageDraw
from project import Project
from terrain import make_context
from exporter import export

CHECK = r'''
using System;
using UnityEngine;
public static class VerifyImport
{
    static void Check(bool valid, string error) { if (!valid) throw new Exception(error); }
    public static void Run()
    {
        var group=ImportHeightmapTerrain.ImportFromManifest(Environment.GetEnvironmentVariable("EH_TEST_MANIFEST"));
        var a=group.transform.Find("Terrain_1_1").GetComponent<Terrain>();
        var b=group.transform.Find("Terrain_1_2").GetComponent<Terrain>();
        var c=group.transform.Find("Terrain_2_1").GetComponent<Terrain>();
        Check(a.rightNeighbor==b && a.bottomNeighbor==c && c.topNeighbor==a, "Vecindad");
        Check(a.transform.position==new Vector3(0,-8000,200), "Coordenadas");
        var east=a.terrainData.GetHeights(128,0,1,129);
        var west=b.terrainData.GetHeights(0,0,1,129);
        for(int i=0;i<129;i++) Check(east[i,0]==west[i,0],"Grieta este");
        var south=a.terrainData.GetHeights(0,0,129,1);
        var north=c.terrainData.GetHeights(0,128,129,1);
        for(int i=0;i<129;i++) Check(south[0,i]==north[0,i],"Grieta sur");
        Check(a.terrainData.IsHole(0,127), "Máscara del exterior");
        Check(!a.terrainData.IsHole(120,4), "Tierra interior");
        Debug.Log("HEIGHTMAP_IMPORT_OK");
    }
}
'''


def run(editor):
    with tempfile.TemporaryDirectory(prefix="EHUnity-", ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        src = folder / "map.png"
        im = Image.new("RGB", (256, 256), (252, 252, 244))
        draw = ImageDraw.Draw(im)
        draw.ellipse((1, 1, 254, 254), fill=(124, 172, 196))
        draw.ellipse((70, 50, 195, 205), fill=(220, 212, 164))
        im.save(src)
        p = Project(rows=2, cols=2)
        p.o.resolution = 129
        p.o.sector_x = 300
        p.o.sector_z = 200
        p.o.formats = ["RAW16", "Importador Unity"]
        p.import_files([src], whole=True)
        dst = folder / "export"
        export(make_context(p), dst)
        project = folder / "UnityCheck"
        scripts = project / "Assets" / "Editor"
        scripts.mkdir(parents=True)
        shutil.copy(dst / "Unity/ImportHeightmapTerrain.cs", scripts)
        (scripts / "VerifyImport.cs").write_text(CHECK, encoding="utf-8")
        (project / "Packages").mkdir()
        (project / "Packages/manifest.json").write_text(json.dumps({"dependencies": {
            "com.unity.modules.terrain": "1.0.0", "com.unity.modules.terrainphysics": "1.0.0", "com.unity.modules.imageconversion": "1.0.0"}}))
        (project / "ProjectSettings").mkdir()
        (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.4.3f1\n")
        log = folder / "unity.log"
        proc = subprocess.run([editor, "-batchmode", "-nographics", "-quit", "-projectPath", str(project),
                               "-executeMethod", "VerifyImport.Run", "-logFile", str(log)],
                              env=dict(os.environ, EH_TEST_MANIFEST=str(dst / "Metadata/world_metadata.json")), timeout=240)
        details = log.read_text("utf-8", errors="replace") if log.exists() else ""
        if proc.returncode or "HEIGHTMAP_IMPORT_OK" not in details:
            raise RuntimeError(details[-5000:] or f"Unity salió con {proc.returncode}.")
        print("Unity: alturas, vecinos, orientación de filas, posiciones y máscara de validez verificados.")


if __name__ == "__main__":
    run(sys.argv[1])

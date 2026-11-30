// 将已筛选并核对的中心线 DXF 输出为真实 DWG，独立回读对象、高程与宽度。
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Runtime;

[assembly:CommandClass(typeof(TerrainPreparedDwgFiles))]
public class TerrainPreparedDwgFiles
{
    [CommandMethod("QXPREPAREDDWGS",CommandFlags.Session)]
    public void Run()
    {
        var json=new JavaScriptSerializer();json.MaxJsonLength=Int32.MaxValue;
        var config=json.Deserialize<Dictionary<string,string>>(File.ReadAllText(Environment.GetEnvironmentVariable("QX_PREPARED_DWG_CONFIG"),Encoding.UTF8));
        var report=new Dictionary<string,object>();
        try
        {
            using(var source=new Database(false,true))
            using(var gcdOnly=new Database(true,true))
            {
                source.DxfIn(config["source"],config["dxf_log"]);
                source.CloseInput(true);
                var gcdIds=new ObjectIdCollection();ObjectId targetModel;
                using(var tx=source.TransactionManager.StartTransaction())
                {
                    var blocks=(BlockTable)tx.GetObject(source.BlockTableId,OpenMode.ForRead);
                    foreach(ObjectId id in (BlockTableRecord)tx.GetObject(blocks[BlockTableRecord.ModelSpace],OpenMode.ForRead))
                    {
                        var point=tx.GetObject(id,OpenMode.ForRead) as DBPoint;
                        if(point!=null && point.Layer=="GCD")gcdIds.Add(id);
                    }
                    tx.Commit();
                }
                using(var tx=gcdOnly.TransactionManager.StartTransaction())
                {
                    targetModel=((BlockTable)tx.GetObject(gcdOnly.BlockTableId,OpenMode.ForRead))[BlockTableRecord.ModelSpace];tx.Commit();
                }
                source.WblockCloneObjects(gcdIds,targetModel,new IdMapping(),DuplicateRecordCloning.Ignore,false);
                var expectedCombined=Audit(source);var expectedGcd=Audit(gcdOnly);
                source.SaveAs(config["combined"],DwgVersion.AC1027);
                gcdOnly.SaveAs(config["gcd"],DwgVersion.AC1027);
                report["combined"]=Verify(config["combined"],expectedCombined,json);
                report["gcd_only"]=Verify(config["gcd"],expectedGcd,json);
                report["passed"]=true;
            }
        }
        catch(System.Exception error){report["passed"]=false;report["error"]=error.ToString();}
        File.WriteAllText(config["report"],json.Serialize(report),new UTF8Encoding(false));
    }

    static Dictionary<string,object> Verify(string path,Dictionary<string,object> expected,JavaScriptSerializer json)
    {
        using(var saved=new Database(false,true))
        {
            saved.ReadDwgFile(path,FileOpenMode.OpenForReadAndReadShare,true,"");saved.CloseInput(true);
            var actual=Audit(saved);
            if(json.Serialize(expected)!=json.Serialize(actual))throw new IOException("DWG 独立回读与输出前不一致");
            actual["path"]=Path.GetFullPath(path);actual["file_sha256"]=HashFile(path);actual["exact_source_geometry_readback"]=true;
            return actual;
        }
    }

    static Dictionary<string,object> Audit(Database db)
    {
        var counts=new Dictionary<string,int>();int points=0,vertices=0,curves=0;
        using(var memory=new MemoryStream())
        using(var bytes=new BinaryWriter(memory))
        using(var tx=db.TransactionManager.StartTransaction())
        {
            var blocks=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForRead);
            foreach(ObjectId id in (BlockTableRecord)tx.GetObject(blocks[BlockTableRecord.ModelSpace],OpenMode.ForRead))
            {
                var entity=(Entity)tx.GetObject(id,OpenMode.ForRead);string key=entity.Layer+"/"+id.ObjectClass.DxfName;
                int old;counts.TryGetValue(key,out old);counts[key]=old+1;bytes.Write(key);
                if(entity.LineWeight!=LineWeight.LineWeight000)throw new IOException("仍有非零线宽");
                var point=entity as DBPoint;var curve=entity as Polyline;
                if(point!=null && point.Layer=="GCD")
                {bytes.Write(point.Position.X);bytes.Write(point.Position.Y);bytes.Write(point.Position.Z);points++;}
                else if(curve!=null && (curve.Layer=="SQX" || curve.Layer=="JQX"))
                {
                    bytes.Write(curve.Elevation);bytes.Write(curve.Closed);bytes.Write(curve.NumberOfVertices);
                    for(int index=0;index<curve.NumberOfVertices;index++)
                    {
                        if(curve.GetStartWidthAt(index)!=0 || curve.GetEndWidthAt(index)!=0)throw new IOException("仍有多段线宽度");
                        var p=curve.GetPoint3dAt(index);bytes.Write(p.X);bytes.Write(p.Y);bytes.Write(p.Z);bytes.Write(curve.GetBulgeAt(index));vertices++;
                    }
                    curves++;
                }
                else throw new IOException("处理文件含不允许的图层或实体");
            }
            bytes.Flush();tx.Commit();
            return new Dictionary<string,object>{{"entity_types",counts},{"gcd_point_count",points},{"contour_count",curves},
                {"contour_vertices_without_repeated_closure",vertices},{"geometry_sha256",Hash(memory.ToArray())},{"widths_zero",true}};
        }
    }

    static string Hash(byte[] data)
    {using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(data)).Replace("-","").ToLowerInvariant();}
    static string HashFile(string path)
    {using(var stream=File.OpenRead(path))using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();}
}

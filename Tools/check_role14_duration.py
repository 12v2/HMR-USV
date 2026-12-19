"""Compile the production duration policy in isolation. Requires .NET 8 SDK, no Unity process."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess,json
root=Path(__file__).resolve().parents[1]
source=(root/'Assets/Scripts/DataCollection/CapturePlan.cs').read_text(encoding='utf-8-sig')
part=source[source.index('[Serializable] public class Duration {'):source.index('[NonSerialized] public Duration duration;')]
cs="""using System;
using System.Linq;
using System.IO;
using System.Text.Json;
public class RoleChannel {
    public string state="";
    public string Status(int i)=>i==0?state:"";
    public bool TrackingMeasurement=>state=="TRACKING";
}
"""+part+"""
public static class Test {
    static Duration Read(string id){
        var p=JsonDocument.Parse(File.ReadAllText("profiles.json")).RootElement.GetProperty("profiles");
        var d=p.EnumerateArray().Select(x=>JsonSerializer.Deserialize<Duration>(x.GetRawText(),
            new JsonSerializerOptions{IncludeFields=true})).Single(x=>x.name==id);
        d.Validate();return d;
    }
    static void Expect(bool ok){if(!ok)throw new Exception("duration check failed");}
    public static void Main(){
        var bus=new RoleChannel();
        var d=Read("Recognition");
        Expect(d.Step(1650,bus)==null);
        bus.state="REQUEST_TRACKING";
        Expect(d.Step(1700,bus)==null);
        Expect(d.Step(1849,bus)==null);
        Expect(d.Step(1850,bus)=="Completed");
        bus.state="";
        Expect(Read("Recognition").Step(3000,bus)=="Timeout");
        bus.state="HANDOFF_FAILED";
        Expect(Read("Handoff").Step(100,bus)=="Failed");
        bus.state="TRACK_FAILED";
        Expect(Read("Tracking").Step(100,bus)=="Failed");
        bus.state="TRACKING";
        var tracking=Read("Tracking");
        for(int t=1;t<4500;t++)Expect(tracking.Step(t,bus)==null);
        Expect(tracking.Step(4500,bus)=="Completed");
        Expect(Read("LongDuration").Step(45000,bus)=="Completed");
        Console.WriteLine("Duration policy PASS (isolated .NET, simulated bus)");
    }
}"""
with TemporaryDirectory() as tmp:
    work=Path(tmp)
    (work/'test.cs').write_text(cs,encoding='utf8')
    (work/'profiles.json').write_bytes((root/'Configs/MaritimeV12/mission_duration_profiles.json').read_bytes())
    sdk=next(x for x in subprocess.check_output(['dotnet','--list-sdks'],text=True).splitlines() if x.startswith('8.'))
    version,folder=sdk.split(' [')
    sdkpath=Path(folder.rstrip(']'))
    refs=next((sdkpath.parent/'packs/Microsoft.NETCore.App.Ref').glob('8.*/ref/net8.0'))
    subprocess.run(['dotnet',str(sdkpath/version/'Roslyn/bincore/csc.dll'),'-nologo','-out:test.dll','test.cs',
        *['-r:'+str(f) for f in refs.glob('*.dll')]],cwd=work,check=True)
    (work/'test.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    subprocess.run(['dotnet','test.dll'],cwd=work,check=True)

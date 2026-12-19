using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class PeerMessageRecord
    {
        public string mission_id,scenario_id,usv_id,sensor_id="p2p",timestamp_utc;
        public long frame_id;
        public string message_id,sender,recipient,direction,message_type,payload;
    }
    // Each peer owns its local journal. A transport can call Append on send or receive.
    public sealed class PeerJournal : IDisposable
    {
        readonly StreamWriter output;
        readonly string peer;
        public PeerJournal(string missionDirectory,string localPeer)
        {
            if (!System.Text.RegularExpressions.Regex.IsMatch(localPeer,"^USV_[0-9]+$")) throw new ArgumentException(nameof(localPeer));
            peer=localPeer;
            string path=Path.Combine(missionDirectory,peer,"Communication");
            Directory.CreateDirectory(path);
            output=new StreamWriter(Path.Combine(path,"messages.jsonl"),true){AutoFlush=true};
        }
        public void Append(PeerMessageRecord record)
        {
            if(record.usv_id!=peer || !(record.direction=="send" && record.sender==peer || record.direction=="receive" && record.recipient==peer))
                throw new ArgumentException("Peer identity or direction mismatch");
            lock(output) output.WriteLine(JsonUtility.ToJson(record));
        }
        public void Dispose()=>output.Dispose();
    }
}

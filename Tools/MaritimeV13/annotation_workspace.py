"""Local-only review UI. Serve listed RGB evidence and append verified human submissions only."""
from common import *
from manual import validate,archive
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
import webbrowser,secrets,urllib.parse

def open_workspace(store,ds):
    base=store.review
    images={'/image/'+t['image_ref']:t['image_ref']for t in records(ds/'ManualReview/tasks.jsonl')}
    key=secrets.token_hex(24)
    page=load(base/'Review.html')
    # Serve the same HTML without giving this server arbitrary filesystem access.
    page=page.replace("'../'+root+'/'+ref","'/image/'+ref").replace('content="OFFLINE_MODE"',f'content="{key}"')
    class Handler(BaseHTTPRequestHandler):
        def headers_for(self,status,kind,n):
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(n))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
            self.end_headers()
        def log_message(self,*a):pass
        def do_GET(self):
            if self.headers.get('Host')!=self.server.address:return self.send_error(403)
            name=urllib.parse.unquote(self.path)
            if name=='/':data=page.encode('utf-8');kind='text/html; charset=utf-8'
            elif name in images:data=store.raw_ref(images[name]).read_bytes();kind='image/png'
            else:return self.send_error(404)
            self.headers_for(200,kind,len(data));self.wfile.write(data)
        def do_POST(self):
            if (self.headers.get('Host')!=self.server.address or self.headers.get('Origin')!=self.server.origin or
                self.path!='/archive' or self.headers.get('X-HMR-Review')!=key):
                return self.send_error(403)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=64*1024*1024:return self.send_error(413)
                data=self.rfile.read(n)
                if len(data)!=n:raise ValueError('incomplete')
                result=archive(store,ds,data)
            except Exception as exc:
                print(type(exc).__name__,str(exc)[:200],flush=True)
                return self.send_error(422,'Invalid submission')
            msg=pack(result).encode('utf-8')
            self.headers_for(200,'application/json',len(msg));self.wfile.write(msg)
    http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    http.address='127.0.0.1:'+str(http.server_port)
    http.origin='http://'+http.address
    return http

if __name__=='__main__':
    store=paths()
    with open_workspace(store,store.dataset(store.cfg['annotationVersion']))as server:
        print(server.origin,store.review/'Submissions',flush=True)
        webbrowser.open(server.origin)
        try:server.serve_forever()
        except KeyboardInterrupt:pass


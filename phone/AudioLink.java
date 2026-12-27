package top.xinmatrix.secretarylab;

import java.io.*;
import android.net.ConnectivityManager;
import android.net.Network;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;

/** Network writes never block AudioRecord. A reconnect starts a fresh conversation. */
final class AudioLink implements SpeechGate.Output, AutoCloseable {
    private final Mic mic;
    private final String mode;
    private final boolean cloud;
    private final BlockingQueue<Piece> queue=new ArrayBlockingQueue<>(40);
    private volatile boolean closed,connected;
    private volatile Socket active;
    private DataOutputStream out;
    private BufferedReader input;
    private boolean recording;
    private volatile Network route;
    private volatile boolean changed;
    private final ConnectivityManager.NetworkCallback watcher=new ConnectivityManager.NetworkCallback(){
        @Override public void onAvailable(Network network) {
            Network previous=route;
            route=network;
            if (!closed && !network.equals(previous)) {
                changed=true;
                if (previous!=null && connected) disconnect();
            }
        }
        @Override public void onLost(Network network) {
            if (!closed && network.equals(route)) {
                route=null;
                if (connected) disconnect();
            }
        }
    };
    private OfflineAudio offline;
    private static final class Piece {
        byte[] pcm;
        int flags,count;
        int kind;
    }

    AudioLink(Mic mic,String mode,boolean cloud) {
        this.mic=mic;
        this.mode=mode;
        this.cloud=cloud;
    }

    static class Refused extends IOException {
        Refused(String reason) {super(reason);}
    }

    private void open(boolean first) throws Exception {
        SSLSocket socket=Peer.connect(mic,s -> active=s);
        out=new DataOutputStream(new BufferedOutputStream(socket.getOutputStream()));
        input=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
        String wire="cloud-barge-chat".equals(mode)?"talk/2":
            mode.startsWith("assist") && mode.endsWith("/3") ? mode.substring(0,mode.length()-1)+"4" : mode;
        String reply=Peer.authenticate(input,out,"quiet1/"+wire);
        if ("BUSY".equals(reply) || "WAIT".equals(reply)) throw new IOException("Busy");
        if (!("OK".equals(reply) && !cloud || cloud && ("OK cloud".equals(reply) || "OK record".equals(reply))))
            throw new Refused("NO_KEY".equals(reply)?"请在电脑上开启语音服务。":"请检查电脑版本与连接。");
        boolean save="record".equals(mode) || "OK record".equals(reply);
        if (!save && "assist-full/3".equals(mode)) throw new Refused("请在电脑上启用录音归档。");
        if (!first && recording!=save) throw new Refused("电脑的录音设置变了，请重新开始。");
        if (closed) throw new IOException("Stopped");
        recording=save;
        if (first && save) offline=new OfflineAudio(mic,"assist-full/3".equals(mode));
    }

    boolean prepare() throws Exception {open(true);return recording;}

    void start() {
        connected=true;
        try {
            ConnectivityManager manager=mic.getSystemService(ConnectivityManager.class);
            route=manager.getActiveNetwork();
            manager.registerDefaultNetworkCallback(watcher);
        } catch (RuntimeException ignored) { /* Timed retries remain available. */ }
        new Thread(this::pump,"voice-transport").start();
    }

    private void pump() {
        int backoff=1;
        try {
            while (!closed) {
                try (VoiceCodec codec=new VoiceCodec()) {
                    if (!connected) {changed=false;open(false);}
                    if (closed) break;
                    connected=true;
                    if (offline!=null) { offline.finish(); offline.upload(); }
                    mic.linked(input,active);
                    boolean reset=false;
                    while (!closed && !active.isClosed()) {
                        Piece item=queue.poll(250,TimeUnit.MILLISECONDS);
                        if (item==null) continue;
                        try {
                            if (item.count!=0) {
                                out.writeByte(0);
                                out.writeByte(item.count);
                                mic.sent+=item.count;
                                out.flush();
                                reset=true;
                            } else if (item.pcm==null) {
                                out.writeByte(3);
                                out.writeInt(++mic.sent | item.flags);
                                out.flush();
                                reset=true;
                            } else {
                                if (reset) {codec.reset();reset=false;}
                                out.writeByte(item.kind);
                                codec.write(out,++mic.sent | item.flags,item.pcm);
                            }
                            backoff=1;
                        } catch (IOException e) {
                            if (offline!=null && item.pcm!=null) offline.append(item.pcm);
                            throw e;
                        }
                    }
                } catch (Refused e) {
                    mic.stopWithMessage(e.getMessage());
                    return;
                } catch (Exception e) {
                    if (closed) break;
                } finally {
                    connected=false;
                    disconnect();
                }
                if (closed) break;
                Piece unsent;
                while ((unsent=queue.poll())!=null) {
                    if (offline!=null && unsent.pcm!=null) offline.append(unsent.pcm);
                }
                mic.offline();
                long end=android.os.SystemClock.elapsedRealtime()+backoff*1000L;
                backoff=Math.min(15,backoff*2);
                while (!closed && !changed && android.os.SystemClock.elapsedRealtime()<end) {
                    Piece item=queue.poll(200,TimeUnit.MILLISECONDS);
                    if (item!=null && item.pcm!=null && offline!=null) offline.append(item.pcm);
                }
            }
        } catch (Exception ex) {
            if (!closed) mic.stopWithMessage("暂存失败，聆听已停止。");
        } finally {
            disconnect();
            if (offline!=null) offline.finish();
        }
    }

    private void offer(Piece item) throws IOException {
        if (closed) return;
        if (!connected) {
            if (offline!=null && item.pcm!=null) offline.append(item.pcm);
            return;
        }
        if (!queue.offer(item)) {
            connected=false;
            disconnect();
            if (item.pcm!=null && offline!=null) offline.append(item.pcm);
        }
    }

    public void quiet(int count) throws IOException {
        Piece p=new Piece();
        p.count=count;
        offer(p);
    }

    public void voice(byte[] pcm,int flags,int kind) throws IOException {
        Piece p=new Piece();
        p.pcm=pcm==null?null:pcm.clone();
        p.flags=flags;
        p.kind=kind;
        offer(p);
    }

    private void disconnect() {
        Socket s=active;
        if (s!=null) try {s.close();} catch (IOException ignored) {}
    }

    public void close() {
        closed=true;
        try {mic.getSystemService(ConnectivityManager.class).unregisterNetworkCallback(watcher);}
        catch (RuntimeException ignored) {}
        disconnect();
    }
}

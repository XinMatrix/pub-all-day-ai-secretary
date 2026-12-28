package top.xinmatrix.secretarylab;

/** Headset-only, after BLE decoding and before the wake and speech detectors.
 * One 100 ms PCM16 little-endian block, no added lookahead or allocations. */
final class HeadsetInput {
    static final int DEFAULT_DB=9;
    private final double max;
    private double last=1.0;

    HeadsetInput(int db){
        max=Math.pow(10,Math.max(0,Math.min(18,db))/20.0);
    }
    void apply(byte[] frame,boolean playback){
        if(max==1.0 || playback){last=1.0;return;}
        int peak=0;
        long sum=0;
        for(int i=0;i<frame.length;i+=2){
            int x=(frame[i]&255)+(frame[i+1]<<8);
            peak=Math.max(peak,Math.abs(x));
            sum+=(long)x*x;
        }
        double rms=Math.sqrt(sum/(frame.length/2.0));
        // Keep quiet gaps quiet. Reserve headroom for sudden close speech.
        if(rms<32 || peak<100){last=1.0;return;}
        double headroom=Math.max(1.0,26000.0/peak);
        double target=Math.min(headroom,Math.min(max,Math.max(1.0,1800.0/rms)));
        target=1.0+(target-1.0)*Math.min(1.0,(rms-32)/64.0);
        double start=Math.min(last,headroom);
        last=target;
        if(start==1.0 && target==1.0)return;
        for(int i=0;i<frame.length;i+=2){
            int x=(frame[i]&255)+(frame[i+1]<<8);
            double scale=start+(target-start)*Math.min(1.0,i/320.0);
            int v=(int)Math.round(x*scale);
            frame[i]=(byte)v;
            frame[i+1]=(byte)(v>>8);
        }
    }
}

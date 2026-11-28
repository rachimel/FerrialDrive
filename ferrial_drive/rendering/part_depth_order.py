"""파츠 깊이 순서를 프래그먼트 셰이더에서 정렬하는 GLSL 조각."""


INSERTION_SORT_LIMIT = 16

INSERTION_ORDER = b"""
    for(int i=1;i<PARTS;++i) {
        int part=order[i], cursor=i;
        float depth=depths[part];
        while(cursor>0) {
            int previous=order[cursor-1];
            if(!(depths[previous]>depth)) break;
            order[cursor]=previous;
            --cursor;
        }
        order[cursor]=part;
    }
"""

QUICK_ORDER = b"""
    ivec2 ranges[PARTS];
    int pending=1;
    ranges[0]=ivec2(0,PARTS-1);
    while(pending>0) {
        --pending;
        int low=ranges[pending].x, high=ranges[pending].y;
        int pivot=order[(low+high)/2];
        float pivotDepth=depths[pivot];
        int left=low, right=high;
        while(left<=right) {
            while(left<=high) {
                int part=order[left];
                float depth=depths[part];
                if(!(depth<pivotDepth || (depth==pivotDepth && part<pivot))) break;
                ++left;
            }
            while(right>=low) {
                int part=order[right];
                float depth=depths[part];
                if(!(depth>pivotDepth || (depth==pivotDepth && part>pivot))) break;
                --right;
            }
            if(left<=right) {
                int part=order[left];
                order[left]=order[right];
                order[right]=part;
                ++left;
                --right;
            }
        }
        if(low<right) { ranges[pending]=ivec2(low,right); ++pending; }
        if(left<high) { ranges[pending]=ivec2(left,high); ++pending; }
    }
"""

def depth_order_shader(part_count):
    return INSERTION_ORDER if part_count <= INSERTION_SORT_LIMIT else QUICK_ORDER

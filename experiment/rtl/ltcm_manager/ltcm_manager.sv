// Single-worker LTCM metadata controller. The SRAM data path is external.
// Reserve descriptors stream in order: committed objects, then progress trials.
module ltcm_manager #(
    parameter integer LTCM_MODE = 3,
    localparam integer LEGACY = 0,
    localparam integer FIXED_INTERVAL = 1,
    localparam integer SPLIT_SCHEDULE = 2,
    localparam integer FULLY_PIPELINED = 3,
    localparam integer DIRECT = 4,
    // DIRECT is the historical stream + early commit preset.
    localparam integer ACTIVE_MODE = LTCM_MODE,
    localparam bit DIRECT_PRESET = ACTIVE_MODE == DIRECT,
    localparam bit IS_STREAM = ACTIVE_MODE == FULLY_PIPELINED || DIRECT_PRESET,
    localparam bit IS_SPLIT = ACTIVE_MODE == SPLIT_SCHEDULE || IS_STREAM,
    localparam bit IS_STAGED = ACTIVE_MODE != LEGACY,
    // Allocation has one transaction context. Only access requests overlap.
    localparam integer ALLOCATION_DEPTH = 0,
    localparam integer TRANSLATION_FRONTEND_DEPTH = IS_STREAM ? 5 : 0,
    localparam integer ACCESS_SCHEDULE_CADENCE = IS_STREAM ? 1 : (IS_SPLIT ? 6 : (IS_STAGED ? 8 : 1)),
    parameter integer SEGMENTS = 4,
    parameter integer BATCH = 16,
    parameter integer PIN_LIMIT = 64,
    parameter integer SLOTS = 64,
    parameter integer PAGE_BYTES = 4096,
    parameter bit SINGLE_PAGE_COMMIT = DIRECT_PRESET,
    localparam integer PAGE_SHIFT = $clog2(PAGE_BYTES),
    localparam integer FRAME_INDEX = 21 - PAGE_SHIFT,
    localparam integer PAGE_COUNT_BITS = FRAME_INDEX + 1
) (
    input wire clk,
    input wire rst_n,

    input wire reserve_valid,
    output wire reserve_ready,
    input wire [4:0] reserve_count,
    input wire [4:0] progress_count,
    input wire [4:0] reserve_new_count,
    input wire reserve_first_dma,
    input wire [1:0] reserve_mode,
    input wire [PAGE_COUNT_BITS-1:0] page_headroom, // In physical pages.
    input wire [6:0] directory_headroom,
    input wire descriptor_valid,
    output wire descriptor_ready,
    input wire [21:0] descriptor_bytes,
    input wire [3:0] descriptor_segments,
    input wire [2:0] descriptor_use,
    input wire [63:0] descriptor_extend,
    input wire descriptor_borrow,
    output wire grant_valid,
    input wire grant_ready,
    output reg [2:0] grant_status,
    output reg [BATCH*64-1:0] grant_handles,

    input wire pin_valid,
    output wire pin_ready,
    input wire [63:0] pin_handle,
    input wire [21:0] pin_bytes,
    output wire translation_valid,
    input wire translation_ready,
    output wire translation_error,
    output wire [3:0] translation_count,
    output wire [SEGMENTS*21-1:0] translation_addresses,
    output wire [SEGMENTS*22-1:0] translation_bytes,

    input wire close_valid,
    output wire close_ready,
    input wire [63:0] close_handle,
    output wire unpin_ready,
    input wire unpin_valid,
    input wire [63:0] unpin_handle,
    output wire close_error,
    output wire unpin_error,
    output wire free_valid,
    output reg [FRAME_INDEX-1:0] free_frame,
    output wire free_directory,
    output wire [PAGE_COUNT_BITS-1:0] available_pages,
    output wire [PAGE_COUNT_BITS-1:0] borrowable_pages,
    output wire [6:0] available_entries,
    output wire progress_pending,
    output wire empty
);
    if (SINGLE_PAGE_COMMIT && !IS_SPLIT) begin : unsupported_commit
        initial $error("SINGLE_PAGE_COMMIT requires split or stream scheduling");
    end
    reg legacy_error;
    reg [3:0] legacy_count;
    reg [SEGMENTS*21-1:0] legacy_addresses;
    reg [SEGMENTS*22-1:0] legacy_bytes;
    // FIXED_INTERVAL captures all channels together. SPLIT_SCHEDULE separates access from allocation. Taps may change while
    // settling. Only the last edge of the issue interval writes live state.
    localparam integer INTERVAL = 8;
    // The fixed schedule budgets seven taps before writeback:
    //   mask -> eligible -> word -> bits -> page -> length -> rank
    //   bitmap -> slot -> runs -> index -> pages -> frame -> protected
    //   delta -> hit -> span -> skip -> left -> take -> next offset
    // The split schedule forwards the first span and walks later spans without the cache.
    reg [INTERVAL-1:0] phase;
    wire issue = !IS_STAGED || phase[0];
    wire advance;
    // Pin, close and unpin share the reference counters. The six-edge
    // cadence is independent of both the bitmap owner and descriptor stalls.
    reg [5:0] access_phase;
    wire access_issue = IS_STREAM || (IS_SPLIT ? access_phase[0] : issue);
    wire access_write = IS_SPLIT ? access_phase[5] : advance;
    always @(posedge clk)
        if (!rst_n) access_phase <= 1;
        else access_phase <= {access_phase[4:0],access_phase[5]};
    assign unpin_ready = access_issue;

    reg held_reserve_valid;
    always @(posedge clk) if (issue) held_reserve_valid <= reserve_valid;
    wire in_reserve_valid = IS_STAGED ? held_reserve_valid : reserve_valid;
    reg [4:0] held_reserve_count;
    always @(posedge clk) if (issue) held_reserve_count <= reserve_count;
    wire [4:0] in_reserve_count = IS_STAGED ? held_reserve_count : reserve_count;
    reg [4:0] held_progress_count;
    always @(posedge clk) if (issue) held_progress_count <= progress_count;
    wire [4:0] in_progress_count = IS_STAGED ? held_progress_count : progress_count;
    reg [4:0] held_reserve_new_count;
    always @(posedge clk) if (issue) held_reserve_new_count <= reserve_new_count;
    wire [4:0] in_reserve_new_count = IS_STAGED ? held_reserve_new_count : reserve_new_count;
    reg held_reserve_first_dma;
    always @(posedge clk) if (issue) held_reserve_first_dma <= reserve_first_dma;
    wire in_reserve_first_dma = IS_STAGED ? held_reserve_first_dma : reserve_first_dma;
    reg [1:0] held_reserve_mode;
    always @(posedge clk) if (issue) held_reserve_mode <= reserve_mode;
    wire [1:0] in_reserve_mode = IS_STAGED ? held_reserve_mode : reserve_mode;
    reg [PAGE_COUNT_BITS-1:0] held_page_headroom;
    always @(posedge clk) if (issue) held_page_headroom <= page_headroom;
    wire [PAGE_COUNT_BITS-1:0] in_page_headroom = IS_STAGED ? held_page_headroom : page_headroom;
    reg [6:0] held_directory_headroom;
    always @(posedge clk) if (issue) held_directory_headroom <= directory_headroom;
    wire [6:0] in_directory_headroom = IS_STAGED ? held_directory_headroom : directory_headroom;
    reg held_descriptor_valid;
    always @(posedge clk) if (issue) held_descriptor_valid <= descriptor_valid;
    wire in_descriptor_valid = IS_STAGED ? held_descriptor_valid : descriptor_valid;
    reg [21:0] held_descriptor_bytes;
    always @(posedge clk) if (issue) held_descriptor_bytes <= descriptor_bytes;
    wire [21:0] in_descriptor_bytes = IS_STAGED ? held_descriptor_bytes : descriptor_bytes;
    reg [3:0] held_descriptor_segments;
    always @(posedge clk) if (issue) held_descriptor_segments <= descriptor_segments;
    wire [3:0] in_descriptor_segments = IS_STAGED ? held_descriptor_segments : descriptor_segments;
    reg [2:0] held_descriptor_use;
    always @(posedge clk) if (issue) held_descriptor_use <= descriptor_use;
    wire [2:0] in_descriptor_use = IS_STAGED ? held_descriptor_use : descriptor_use;
    reg [63:0] held_descriptor_extend;
    always @(posedge clk) if (issue) held_descriptor_extend <= descriptor_extend;
    wire [63:0] in_descriptor_extend = IS_STAGED ? held_descriptor_extend : descriptor_extend;
    reg held_descriptor_borrow;
    always @(posedge clk) if (issue) held_descriptor_borrow <= descriptor_borrow;
    wire in_descriptor_borrow = IS_STAGED ? held_descriptor_borrow : descriptor_borrow;
    reg held_grant_ready;
    always @(posedge clk) if (issue) held_grant_ready <= grant_ready;
    wire in_grant_ready = IS_STAGED ? held_grant_ready : grant_ready;
    // Sample the lifetime flags on the same edge as the request. A grant
    // published later in the access frontend cannot validate a stale pin.
    reg [SLOTS-1:0] at_access, was_closing, hidden_at_issue;
    always @(posedge clk) if (access_issue) begin
        at_access <= active;
        was_closing <= closing;
        hidden_at_issue <= committed_slots;
    end
    wire [SLOTS-1:0] access_closing = IS_SPLIT ? was_closing : closing;
    wire [SLOTS-1:0] visible_active = IS_SPLIT ? at_access : active;
    reg held_pin_valid;
    always @(posedge clk) if (access_issue) held_pin_valid <= pin_valid;
    wire in_pin_valid = IS_STAGED ? held_pin_valid : pin_valid;
    reg [63:0] held_pin_handle;
    always @(posedge clk) if (access_issue) held_pin_handle <= pin_handle;
    wire [63:0] in_pin_handle = IS_STAGED ? held_pin_handle : pin_handle;
    reg [21:0] held_pin_bytes;
    always @(posedge clk) if (access_issue) held_pin_bytes <= pin_bytes;
    wire [21:0] in_pin_bytes = IS_STAGED ? held_pin_bytes : pin_bytes;
    reg held_translation_ready;
    always @(posedge clk) if (access_issue) held_translation_ready <= translation_ready;
    wire in_translation_ready = IS_STAGED ? held_translation_ready : translation_ready;
    reg held_close_valid;
    always @(posedge clk) if (access_issue) held_close_valid <= close_valid;
    wire in_close_valid = IS_STAGED ? held_close_valid : close_valid;
    reg [63:0] held_close_handle;
    always @(posedge clk) if (access_issue) held_close_handle <= close_handle;
    wire [63:0] in_close_handle = IS_STAGED ? held_close_handle : close_handle;
    reg held_unpin_valid;
    always @(posedge clk) if (access_issue) held_unpin_valid <= unpin_valid;
    wire in_unpin_valid = IS_STAGED ? held_unpin_valid : unpin_valid;
    reg [63:0] held_unpin_handle;
    always @(posedge clk) if (access_issue) held_unpin_handle <= unpin_handle;
    wire [63:0] in_unpin_handle = IS_STAGED ? held_unpin_handle : unpin_handle;

    reg core_translation_valid;
    reg translation_consumed;
    always @(posedge clk)
        if (!rst_n || access_write) translation_consumed <= 0;
        else if (translation_valid && translation_ready) translation_consumed <= 1;

    reg core_grant_valid;
    reg grant_consumed;
    always @(posedge clk)
        if (!rst_n || advance) grant_consumed <= 0;
        else if (grant_valid && grant_ready) grant_consumed <= 1;
    assign grant_valid = core_grant_valid && (!IS_STAGED || !grant_consumed);
    reg core_free_valid;
    reg returned;
    always @(posedge clk) returned <= rst_n && advance && retire;
    assign free_valid = IS_SPLIT ? returned : issue && core_free_valid;
    reg core_free_directory;
    assign free_directory = (IS_SPLIT ? returned : issue) && core_free_directory;
    reg core_unpin_error;
    assign unpin_error = access_issue && core_unpin_error;
    reg core_close_error;
    assign close_error = access_issue && core_close_error;
    localparam integer FRAMES = 1 << FRAME_INDEX;
    localparam integer WORD_INDEX = FRAME_INDEX - 6;
    localparam integer WORDS = FRAMES / 64;
    localparam [PAGE_COUNT_BITS-1:0] TOTAL_PAGES = PAGE_COUNT_BITS'(FRAMES);
    localparam [PAGE_COUNT_BITS-1:0] MIN_DMA_PAGES = PAGE_COUNT_BITS'(4096 / PAGE_BYTES);
    localparam integer SLOT_INDEX = $clog2(SLOTS);
    localparam integer GENERATION_BITS = 42 - SLOT_INDEX;
    localparam integer BATCH_INDEX = $clog2(BATCH);
    localparam integer SEGMENT_INDEX = $clog2(SEGMENTS);

    localparam [2:0] GRANTED = 0, DIRECTORY = 2, PAGES = 3, FRAGMENTED = 4, INVALID = 5;
    localparam [1:0] CHECK = 0, PROTECT = 1, CLAIM = 2;
    localparam [2:0] DMA = 5, OUTPUT_OBJECT = 6;
    localparam [3:0] IDLE = 0, DESCRIPTOR = 1, PREPARE = 2, SINGLE = 3, SCAN = 4,
                     PICK = 5, NEXT = 6, COMMIT = 7, PUBLISH = 8;

    reg [3:0] state;
    reg [FRAMES-1:0] busy, protected_frames;
    reg [SLOTS-1:0] active, closing;
    reg [5:0] protected_entries;
    reg [PAGE_COUNT_BITS-1:0] protected_page_count;
    reg [PAGE_COUNT_BITS-1:0] borrowed_pages;
    reg [PAGE_COUNT_BITS-1:0] used_frames;
    reg [6:0] used_entries;
    reg [GENERATION_BITS-1:0] generation [0:SLOTS-1];
    reg [20:0] end_byte [0:SLOTS-1];
    reg [2:0] object_use [0:SLOTS-1];
    reg [3:0] run_count [0:SLOTS-1];
    reg [SEGMENTS*FRAME_INDEX-1:0] run_first [0:SLOTS-1];
    reg [SEGMENTS*FRAME_INDEX-1:0] run_pages_minus_one [0:SLOTS-1];
    reg [6:0] pins [0:SLOTS-1];
    reg [6:0] total_pins;

    reg [FRAMES-1:0] trial, candidate;
    reg [PAGE_COUNT_BITS-1:0] trial_borrowed_pages;
    reg [SLOTS-1:0] trial_slots, extended_slots, committed_slots, new_slots;
    reg [PAGE_COUNT_BITS-1:0] trial_frames, candidate_frames;
    reg [6:0] new_entries;
    reg [4:0] req_count, trial_count, index, commit_index;
    reg [4:0] expected_new_entries;
    reg [1:0] mode;
    reg [PAGE_COUNT_BITS-1:0] page_reserve;
    reg mandatory_margin;
    reg [BATCH-1:0] tx_merged;

    reg [SLOT_INDEX-1:0] tx_slot [0:BATCH-1];
    reg [20:0] tx_end [0:BATCH-1];
    reg [2:0] tx_use [0:BATCH-1];
    reg [3:0] tx_count [0:BATCH-1];
    reg [SEGMENTS*FRAME_INDEX-1:0] tx_first [0:BATCH-1], tx_pages_minus_one [0:BATCH-1];
    reg [63:0] tx_handle [0:BATCH-1];

    reg [PAGE_COUNT_BITS-1:0] allocation_pages, remaining, scan_cursor;
    reg [3:0] segment_limit, picked;
    reg [3:0] existing_runs;
    reg extending, merge_tail;
    reg borrowing;
    reg [SLOT_INDEX-1:0] slot;
    reg [21:0] object_bytes, extension_offset;
    reg [2:0] usage;
    reg [FRAME_INDEX-1:0] best_first [0:SEGMENTS-1];
    reg [PAGE_COUNT_BITS-1:0] best_pages [0:SEGMENTS-1];
    reg [WORD_INDEX-1:0] free_word;

    function automatic [2:0] first_in_octet(input [7:0] mask);
        reg [3:0] nibble;
        reg [1:0] pair;
        begin
            first_in_octet[2] = !(|mask[3:0]);
            nibble = first_in_octet[2] ? mask[7:4] : mask[3:0];
            first_in_octet[1] = !(|nibble[1:0]);
            pair = first_in_octet[1] ? nibble[3:2] : nibble[1:0];
            first_in_octet[0] = !pair[0];
        end
    endfunction

    // Parallel octet encoders avoid a cascade of six wide conditional shifts.
    function automatic [5:0] first_in_word(input [63:0] mask);
        integer k;
        reg [7:0] nonempty;
        reg [2:0] lo;
        begin
            lo = 0;
            for (k = 0; k < 8; k = k+1) begin
                nonempty[k] = |mask[8*k +: 8];
                if (!(|(mask & ((64'd1 << (8*k))-1))) && nonempty[k])
                    lo = lo | first_in_octet(mask[8*k +: 8]);
            end
            first_in_word = {first_in_octet(nonempty), |mask ? lo : 3'd7};
        end
    endfunction

    function automatic [SLOT_INDEX-1:0] first_slot(input [SLOTS-1:0] mask);
        reg [127:0] banks;
        begin
            banks = 128'(mask);
            first_slot = (SLOTS <= 64 || |banks[63:0]) ?
                SLOT_INDEX'(first_in_word(banks[63:0])) :
                SLOT_INDEX'({1'b1, first_in_word(banks[127:64])});
        end
    endfunction

    function automatic [WORD_INDEX-1:0] first_word(input [WORDS-1:0] words);
        reg [15:0] octets;
        begin
            octets = 16'(words);
            first_word = (WORDS <= 8 || |octets[7:0]) ?
                WORD_INDEX'(first_in_octet(octets[7:0])) :
                WORD_INDEX'({1'b1, first_in_octet(octets[15:8])});
        end
    endfunction

    function automatic [WORDS-1:0] nonempty_words(input [FRAMES-1:0] mask);
        integer w;
        begin
            for (w = 0; w < WORDS; w = w+1) nonempty_words[w] = |mask[w*64 +: 64];
        end
    endfunction

    function automatic [FRAMES-1:0] page_range(input [PAGE_COUNT_BITS-1:0] first, input [PAGE_COUNT_BITS-1:0] last);
        begin
            page_range = ({FRAMES{1'b1}} << first) & ~({FRAMES{1'b1}} << last);
        end
    endfunction

    function automatic [63:0] handle(input [SLOT_INDEX-1:0] id,
                                      input [GENERATION_BITS-1:0] version);
        handle = {1'b1, version, id, 21'b0};
    endfunction


    wire [GENERATION_BITS-1:0] d_pin_version = generation[in_pin_handle[21 +: SLOT_INDEX]];
    reg [GENERATION_BITS-1:0] q_pin_version;
    always @(posedge clk) q_pin_version <= d_pin_version;
    wire [GENERATION_BITS-1:0] pin_version = IS_STAGED ? q_pin_version : d_pin_version;
    wire d_valid_pin = 8'(in_pin_handle[21 +: SLOT_INDEX]) < 8'(SLOTS) && in_pin_handle[63] && visible_active[in_pin_handle[21 +: SLOT_INDEX]] && pin_version == in_pin_handle[62 -: GENERATION_BITS];
    reg q_valid_pin;
    always @(posedge clk) q_valid_pin <= d_valid_pin;
    wire valid_pin = IS_STAGED ? q_valid_pin : d_valid_pin;
    wire [GENERATION_BITS-1:0] d_close_version = generation[in_close_handle[21 +: SLOT_INDEX]];
    reg [GENERATION_BITS-1:0] q_close_version;
    always @(posedge clk) q_close_version <= d_close_version;
    wire [GENERATION_BITS-1:0] close_version = IS_STAGED ? q_close_version : d_close_version;
    wire d_valid_close = 8'(in_close_handle[21 +: SLOT_INDEX]) < 8'(SLOTS) && in_close_handle[63] && visible_active[in_close_handle[21 +: SLOT_INDEX]] && close_version == in_close_handle[62 -: GENERATION_BITS];
    reg q_valid_close;
    always @(posedge clk) q_valid_close <= d_valid_close;
    wire valid_close = IS_STAGED ? q_valid_close : d_valid_close;
    wire [GENERATION_BITS-1:0] d_unpin_version = generation[in_unpin_handle[21 +: SLOT_INDEX]];
    reg [GENERATION_BITS-1:0] q_unpin_version;
    always @(posedge clk) q_unpin_version <= d_unpin_version;
    wire [GENERATION_BITS-1:0] unpin_version = IS_STAGED ? q_unpin_version : d_unpin_version;
    wire d_valid_unpin = 8'(in_unpin_handle[21 +: SLOT_INDEX]) < 8'(SLOTS) && in_unpin_handle[63] && visible_active[in_unpin_handle[21 +: SLOT_INDEX]] && unpin_version == in_unpin_handle[62 -: GENERATION_BITS];
    reg q_valid_unpin;
    always @(posedge clk) q_valid_unpin <= d_valid_unpin;
    wire valid_unpin = IS_STAGED ? q_valid_unpin : d_valid_unpin;
    wire [GENERATION_BITS-1:0] d_descriptor_extend_version = generation[in_descriptor_extend[21 +: SLOT_INDEX]];
    reg [GENERATION_BITS-1:0] q_descriptor_extend_version;
    always @(posedge clk) q_descriptor_extend_version <= d_descriptor_extend_version;
    wire [GENERATION_BITS-1:0] descriptor_extend_version = IS_STAGED ? q_descriptor_extend_version : d_descriptor_extend_version;
    wire d_valid_descriptor_extend = 8'(in_descriptor_extend[21 +: SLOT_INDEX]) < 8'(SLOTS) && in_descriptor_extend[63] && active[in_descriptor_extend[21 +: SLOT_INDEX]] && descriptor_extend_version == in_descriptor_extend[62 -: GENERATION_BITS];
    reg q_valid_descriptor_extend;
    always @(posedge clk) q_valid_descriptor_extend <= d_valid_descriptor_extend;
    wire valid_descriptor_extend = IS_STAGED ? q_valid_descriptor_extend : d_valid_descriptor_extend;
    wire [SLOT_INDEX-1:0] extension_slot = in_descriptor_extend[21 +: SLOT_INDEX];
    reg q_is_extension;
    always @(posedge clk) q_is_extension <= |in_descriptor_extend;
    wire is_extension = IS_STAGED ? q_is_extension : |in_descriptor_extend;
    wire [SLOT_INDEX-1:0] d_slot_choice = first_slot(~trial_slots);
    reg [SLOT_INDEX-1:0] q_slot_choice;
    always @(posedge clk) q_slot_choice <= d_slot_choice;
    wire [SLOT_INDEX-1:0] slot_choice = IS_STAGED ? q_slot_choice : d_slot_choice;
    wire [SLOT_INDEX-1:0] d_descriptor_slot = !is_extension ? slot_choice : extension_slot;
    reg [SLOT_INDEX-1:0] q_descriptor_slot;
    always @(posedge clk) q_descriptor_slot <= d_descriptor_slot;
    wire [SLOT_INDEX-1:0] descriptor_slot = IS_STAGED ? q_descriptor_slot : d_descriptor_slot;
    wire [PAGE_COUNT_BITS-1:0] d_descriptor_pages = PAGE_COUNT_BITS'((in_descriptor_bytes + 22'(PAGE_BYTES - 1)) >> PAGE_SHIFT);
    reg [PAGE_COUNT_BITS-1:0] q_descriptor_pages;
    always @(posedge clk) q_descriptor_pages <= d_descriptor_pages;
    wire [PAGE_COUNT_BITS-1:0] descriptor_pages = IS_STAGED ? q_descriptor_pages : d_descriptor_pages;
    wire protect_margin = protected_entries != 0 && in_reserve_mode != CLAIM && !in_reserve_first_dma;
    wire [8:0] d_required_entries = 9'(used_entries) + 9'(in_reserve_new_count) + 9'(in_progress_count)
        + (in_reserve_mode == CLAIM ? 9'd0 : 9'(protected_entries))
        + (protect_margin && in_directory_headroom == 0 ? 9'd1 : 9'(in_directory_headroom));
    reg [8:0] q_required_entries;
    always @(posedge clk) q_required_entries <= d_required_entries;
    wire [8:0] required_entries = IS_STAGED ? q_required_entries : d_required_entries;
    wire [PAGE_COUNT_BITS-1:0] page_margin = mandatory_margin && page_reserve < MIN_DMA_PAGES ? MIN_DMA_PAGES : page_reserve;
    // During descriptor validation, speculate only on unprotected free
    // frames. A borrow, claim, extension or trial always uses PREPARE.
    wire direct_read = SINGLE_PAGE_COMMIT && state == DESCRIPTOR;
    wire [FRAMES-1:0] d_allocation_mask = direct_read ? trial | protected_frames :
                                       borrowing ? trial | ~protected_frames :
                                       mode == CLAIM ? trial : trial | protected_frames;
    reg [FRAMES-1:0] q_allocation_mask;
    always @(posedge clk) q_allocation_mask <= d_allocation_mask;
    wire [FRAMES-1:0] allocation_mask = IS_STAGED ? q_allocation_mask : d_allocation_mask;
    wire [FRAMES-1:0] d_run_start_mask = ~allocation_mask & ({FRAMES{1'b1}} << scan_cursor);
    reg [FRAMES-1:0] q_run_start_mask;
    always @(posedge clk) q_run_start_mask <= d_run_start_mask;
    wire [FRAMES-1:0] run_start_mask = IS_STAGED ? q_run_start_mask : d_run_start_mask;
    wire [WORD_INDEX-1:0] d_run_start_word = first_word(nonempty_words(run_start_mask));
    reg [WORD_INDEX-1:0] q_run_start_word;
    always @(posedge clk) q_run_start_word <= d_run_start_word;
    wire [WORD_INDEX-1:0] run_start_word = IS_STAGED ? q_run_start_word : d_run_start_word;
    wire [63:0] d_run_start_bits = run_start_mask[{run_start_word,6'b0} +: 64];
    reg [63:0] q_run_start_bits;
    always @(posedge clk) q_run_start_bits <= d_run_start_bits;
    wire [63:0] run_start_bits = IS_STAGED ? q_run_start_bits : d_run_start_bits;
    wire [PAGE_COUNT_BITS-1:0] d_run_start = |run_start_mask ? {1'b0, run_start_word, first_in_word(run_start_bits)} : TOTAL_PAGES;
    reg [PAGE_COUNT_BITS-1:0] q_run_start;
    always @(posedge clk) q_run_start <= d_run_start;
    wire [PAGE_COUNT_BITS-1:0] run_start = IS_STAGED ? q_run_start : d_run_start;
    // The first occupied frame immediately following an eligible free
    // frame ends the first run. The cursor excludes earlier transitions.
    wire [FRAMES-1:0] d_run_end_mask = allocation_mask & (d_run_start_mask << 1);
    reg [FRAMES-1:0] q_run_end_mask;
    always @(posedge clk) q_run_end_mask <= d_run_end_mask;
    wire [FRAMES-1:0] run_end_mask = IS_STAGED ? q_run_end_mask : d_run_end_mask;
    wire [WORD_INDEX-1:0] d_run_end_word = first_word(nonempty_words(run_end_mask));
    reg [WORD_INDEX-1:0] q_run_end_word;
    always @(posedge clk) q_run_end_word <= d_run_end_word;
    wire [WORD_INDEX-1:0] run_end_word = IS_STAGED ? q_run_end_word : d_run_end_word;
    wire [63:0] d_run_end_bits = run_end_mask[{run_end_word,6'b0} +: 64];
    reg [63:0] q_run_end_bits;
    always @(posedge clk) q_run_end_bits <= d_run_end_bits;
    wire [63:0] run_end_bits = IS_STAGED ? q_run_end_bits : d_run_end_bits;
    wire [PAGE_COUNT_BITS-1:0] d_run_end = |run_end_mask ? {1'b0, run_end_word, first_in_word(run_end_bits)} : TOTAL_PAGES;
    reg [PAGE_COUNT_BITS-1:0] q_run_end;
    always @(posedge clk) q_run_end <= d_run_end;
    wire [PAGE_COUNT_BITS-1:0] run_end = IS_STAGED ? q_run_end : d_run_end;
    wire [PAGE_COUNT_BITS-1:0] d_scan_length = run_end - run_start;
    reg [PAGE_COUNT_BITS-1:0] q_scan_length;
    always @(posedge clk) q_scan_length <= d_scan_length;
    wire [PAGE_COUNT_BITS-1:0] scan_length = IS_STAGED ? q_scan_length : d_scan_length;
    wire [3:0] tail_index = 4'(existing_runs - 1'b1);
    reg [3:0] q_append_index, q_tail_index;
    always @(posedge clk) begin
        q_append_index <= existing_runs + picked;
        q_tail_index <= tail_index;
    end
    wire [3:0] append_index = IS_STAGED ? q_append_index : existing_runs + picked;
    wire [3:0] merge_index = IS_STAGED ? q_tail_index : tail_index;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_tail_starts = run_first[slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_tail_starts;
    always @(posedge clk) q_tail_starts <= d_tail_starts;
    wire [SEGMENTS*FRAME_INDEX-1:0] tail_starts = IS_STAGED ? q_tail_starts : d_tail_starts;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_tail_lengths = run_pages_minus_one[slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_tail_lengths;
    always @(posedge clk) q_tail_lengths <= d_tail_lengths;
    wire [SEGMENTS*FRAME_INDEX-1:0] tail_lengths = IS_STAGED ? q_tail_lengths : d_tail_lengths;
    wire [FRAME_INDEX-1:0] d_tail_start = tail_starts[tail_index*FRAME_INDEX +: FRAME_INDEX];
    reg [FRAME_INDEX-1:0] q_tail_start;
    always @(posedge clk) q_tail_start <= d_tail_start;
    wire [FRAME_INDEX-1:0] tail_start = IS_STAGED ? q_tail_start : d_tail_start;
    wire [FRAME_INDEX-1:0] d_tail_length = tail_lengths[tail_index*FRAME_INDEX +: FRAME_INDEX];
    reg [FRAME_INDEX-1:0] q_tail_length;
    always @(posedge clk) q_tail_length <= d_tail_length;
    wire [FRAME_INDEX-1:0] tail_length = IS_STAGED ? q_tail_length : d_tail_length;
    wire [PAGE_COUNT_BITS-1:0] d_tail_next = {1'b0, tail_start} +
                            {1'b0, tail_length} + 1'b1;
    reg [PAGE_COUNT_BITS-1:0] q_tail_next;
    always @(posedge clk) q_tail_next <= d_tail_next;
    wire [PAGE_COUNT_BITS-1:0] tail_next = IS_STAGED ? q_tail_next : d_tail_next;
    wire [PAGE_COUNT_BITS-1:0] d_tail_stop = tail_next + allocation_pages;
    reg [PAGE_COUNT_BITS-1:0] q_tail_stop;
    always @(posedge clk) q_tail_stop <= d_tail_stop;
    wire [PAGE_COUNT_BITS-1:0] tail_stop = IS_STAGED ? q_tail_stop : d_tail_stop;
    wire [FRAMES-1:0] d_tail_mask = page_range(tail_next, tail_stop);
    reg [FRAMES-1:0] q_tail_mask;
    always @(posedge clk) q_tail_mask <= d_tail_mask;
    wire [FRAMES-1:0] tail_mask = IS_STAGED ? q_tail_mask : d_tail_mask;
    wire d_adjacent = extending && ({1'b0, tail_next} + {1'b0, allocation_pages} <= {1'b0, TOTAL_PAGES}) &&
                    !(|(allocation_mask & tail_mask));
    reg q_adjacent;
    always @(posedge clk) q_adjacent <= d_adjacent;
    wire adjacent = IS_STAGED ? q_adjacent : d_adjacent;
    wire [PAGE_COUNT_BITS-1:0] d_take_pages = best_pages[SEGMENT_INDEX'(picked)] < remaining ? best_pages[SEGMENT_INDEX'(picked)] : remaining;
    reg [PAGE_COUNT_BITS-1:0] q_take_pages;
    always @(posedge clk) q_take_pages <= d_take_pages;
    wire [PAGE_COUNT_BITS-1:0] take_pages = IS_STAGED ? q_take_pages : d_take_pages;
    wire [SLOT_INDEX-1:0] close_slot = in_close_handle[21 +: SLOT_INDEX];
    wire [SLOT_INDEX-1:0] unpin_slot = in_unpin_handle[21 +: SLOT_INDEX];
    wire [SLOT_INDEX-1:0] pin_slot = in_pin_handle[21 +: SLOT_INDEX];
    wire d_good_close = valid_close && !access_closing[close_slot] && in_close_handle[20:0] == 0;
    reg q_good_close;
    always @(posedge clk) q_good_close <= d_good_close;
    wire good_close = IS_STAGED ? q_good_close : d_good_close;
    wire [6:0] d_unpin_count = pins[unpin_slot];
    reg [6:0] q_unpin_count;
    always @(posedge clk) q_unpin_count <= d_unpin_count;
    wire [6:0] unpin_count = IS_STAGED ? q_unpin_count : d_unpin_count;
    wire d_good_unpin = valid_unpin && unpin_count != 0;
    reg q_good_unpin;
    always @(posedge clk) q_good_unpin <= d_good_unpin;
    wire good_unpin = IS_STAGED ? q_good_unpin : d_good_unpin;
    wire [22:0] pin_end = {2'b0, in_pin_handle[20:0]} + {1'b0, in_pin_bytes};
    // A committed extension hides its added logical range until publication.
    reg [20:0] visible_end [0:SLOTS-1];
    wire [20:0] d_pin_extent = end_byte[pin_slot];
    reg [20:0] q_pin_extent;
    always @(posedge clk) if (IS_STREAM || !IS_SPLIT || access_phase[1]) q_pin_extent <= d_pin_extent;
    wire [20:0] pin_extent = IS_STAGED ? q_pin_extent : d_pin_extent;
    wire [20:0] d_old_extent = visible_end[pin_slot];
    reg [20:0] q_old_extent;
    always @(posedge clk) if (IS_STREAM || !IS_SPLIT || access_phase[1]) q_old_extent <= d_old_extent;
    wire [20:0] old_extent = IS_STAGED ? q_old_extent : d_old_extent;
    // The extent read occurs one edge after acceptance. Keep the old
    // boundary if publication or a directory write coincides with issue.
    reg use_old_extent;
    always @(posedge clk) if (IS_STREAM || access_phase[1]) use_old_extent <= hidden_at_issue[pin_slot] || committed_slots[pin_slot];
    wire [20:0] d_pin_visible_end = (IS_SPLIT ? use_old_extent : committed_slots[pin_slot]) ? old_extent : pin_extent;
    reg [20:0] q_pin_visible_end;
    always @(posedge clk) q_pin_visible_end <= d_pin_visible_end;
    wire [20:0] pin_visible_end = IS_STAGED ? q_pin_visible_end : d_pin_visible_end;
    reg [22:0] captured_end;
    always @(posedge clk) captured_end <= pin_end;
    wire d_good_pin = valid_pin && !access_closing[pin_slot] && in_pin_bytes != 0 &&
                    (IS_SPLIT ? captured_end : pin_end) <= {2'b0, pin_visible_end} + 23'd1;
    reg q_good_pin;
    always @(posedge clk) q_good_pin <= d_good_pin;
    wire good_pin = IS_STAGED ? q_good_pin : d_good_pin;

    reg [SLOTS-1:0] reclaimable;
    integer s;
    always @* begin
        for (s = 0; s < SLOTS; s = s+1)
            reclaimable[s] = closing[s] && pins[s] == 0;
    end
    // A run holds the bitmap write port until its last page. Directory
    // metadata stays private to the closing slot during the reverse walk.
    reg draining, burst;
    reg [FRAME_INDEX-1:0] burst_frame, burst_pages;
    wire [SLOTS-1:0] d_retire_bitmap = reclaimable;
    reg [SLOTS-1:0] q_retire_bitmap;
    always @(posedge clk) if (!IS_SPLIT || (issue && !burst)) q_retire_bitmap <= d_retire_bitmap;
    wire [SLOTS-1:0] retire_bitmap = IS_STAGED ? q_retire_bitmap : d_retire_bitmap;
    wire [SLOT_INDEX-1:0] d_retire_slot = first_slot(retire_bitmap);
    reg [SLOT_INDEX-1:0] q_retire_slot;
    always @(posedge clk) q_retire_slot <= d_retire_slot;
    wire [SLOT_INDEX-1:0] retire_slot = IS_STAGED ? q_retire_slot : d_retire_slot;
    wire [3:0] d_retire_runs = run_count[retire_slot];
    reg [3:0] q_retire_runs;
    always @(posedge clk) q_retire_runs <= d_retire_runs;
    wire [3:0] retire_runs = IS_STAGED ? q_retire_runs : d_retire_runs;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_retire_starts = run_first[retire_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_retire_starts;
    always @(posedge clk) q_retire_starts <= d_retire_starts;
    wire [SEGMENTS*FRAME_INDEX-1:0] retire_starts = IS_STAGED ? q_retire_starts : d_retire_starts;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_retire_lengths = run_pages_minus_one[retire_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_retire_lengths;
    always @(posedge clk) q_retire_lengths <= d_retire_lengths;
    wire [SEGMENTS*FRAME_INDEX-1:0] retire_lengths = IS_STAGED ? q_retire_lengths : d_retire_lengths;
    wire [3:0] d_retire_index = retire_runs - 1'b1;
    reg [3:0] q_retire_index;
    always @(posedge clk) q_retire_index <= d_retire_index;
    wire [3:0] retire_index = IS_STAGED ? q_retire_index : d_retire_index;
    wire [FRAME_INDEX-1:0] d_retire_pages = retire_lengths[retire_index*FRAME_INDEX +: FRAME_INDEX];
    reg [FRAME_INDEX-1:0] q_retire_pages;
    always @(posedge clk) q_retire_pages <= d_retire_pages;
    wire [FRAME_INDEX-1:0] retire_pages = IS_SPLIT && burst ? burst_pages : IS_STAGED ? q_retire_pages : d_retire_pages;
    wire [FRAME_INDEX-1:0] d_retire_start = retire_starts[retire_index*FRAME_INDEX +: FRAME_INDEX];
    reg [FRAME_INDEX-1:0] q_retire_start;
    always @(posedge clk) q_retire_start <= d_retire_start;
    wire [FRAME_INDEX-1:0] retire_start = IS_STAGED ? q_retire_start : d_retire_start;
    wire [FRAME_INDEX-1:0] d_retire_frame = retire_start + retire_pages;
    reg [FRAME_INDEX-1:0] q_retire_frame;
    always @(posedge clk) q_retire_frame <= d_retire_frame;
    wire [FRAME_INDEX-1:0] retire_frame = IS_SPLIT && burst ? burst_frame : IS_STAGED ? q_retire_frame : d_retire_frame;
    // Decode the selected frame and slot before the shared bitmap write.
    // A two-cycle burst step still has one edge for this decode.
    reg [FRAMES-1:0] return_bit;
    reg [SLOTS-1:0] return_entry;
    always @(posedge clk) begin
        return_bit <= FRAMES'(1) << retire_frame;
        return_entry <= SLOTS'(1) << retire_slot;
    end
    wire must_retire = state == IDLE && |reclaimable;
    wire d_retire = must_retire;
    reg q_retire;
    always @(posedge clk) q_retire <= d_retire;
    wire retire = IS_SPLIT ? draining : IS_STAGED ? q_retire : d_retire;
    // Short states retire as soon as their last registered tap is valid.
    // Only the header and descriptor states wait for external input.
    reg finish, write_enable;
    always @* begin
        case (state)
            IDLE: finish = (draining || (issue && must_retire)) ? (burst ? phase[0] : phase[6]) : phase[1];
            DESCRIPTOR: finish = phase[4];
            PREPARE: finish = extending ? phase[5] : phase[1];
            SINGLE, NEXT, COMMIT: finish = phase[1];
            PICK: finish = phase[2];
            PUBLISH: finish = phase[0];
            default: finish = phase[6];
        endcase
    end
    always @(posedge clk)
        if (!rst_n || advance) write_enable <= 0;
        else write_enable <= finish;
    assign advance = !IS_STAGED || (IS_SPLIT ? write_enable : phase[INTERVAL-1]);
    wire wait_input = (state == IDLE && !must_retire && !(reserve_valid && reserve_ready)) ||
                      (state == DESCRIPTOR && !descriptor_valid);
    always @(posedge clk) begin
        if (!rst_n || advance) phase <= 1;
        else if (!IS_SPLIT || !issue || !wait_input)
            phase <= {phase[INTERVAL-2:0],phase[INTERVAL-1]};
        if (!rst_n) begin
            draining <= 0;
            burst <= 0;
        end else if (IS_SPLIT) begin
            if (issue) draining <= must_retire;
            if (advance) begin
                draining <= 0;
                burst <= draining && retire_pages != 0;
                burst_frame <= retire_frame - 1'b1;
                burst_pages <= retire_pages - 1'b1;
            end
        end
    end
    wire accept_reserve = state == IDLE && (!core_grant_valid || in_grant_ready ||
                                             (IS_SPLIT && grant_consumed)) && !retire;
    assign reserve_ready = issue && state == IDLE && (!grant_valid || grant_ready) && !must_retire;
    assign descriptor_ready = issue && state == DESCRIPTOR;
    assign close_ready = access_issue;
    // Report allocatable capacity. A closing object's directory entry belongs
    // to that object until its last physical page has retired.
    assign borrowable_pages = protected_page_count - borrowed_pages;
    assign available_pages = TOTAL_PAGES - used_frames - borrowable_pages;
    assign available_entries = 7'(SLOTS) - used_entries - {1'b0, protected_entries};
    assign progress_pending = protected_entries != 0;
    assign empty = used_frames == 0 && protected_entries == 0;

    reg translating;
    reg [SEGMENTS*FRAME_INDEX-1:0] translating_first, translating_pages_minus_one;
    reg [42:0] translating_tag;
    reg [21:0] pending_bytes;
    reg [20:0] logical_offset;
    reg [21:0] segment_logical;
    reg [3:0] segment_index;
    reg [42:0] cache_tag [0:3];
    reg [21:0] cache_logical [0:3], cache_length [0:3];
    reg [20:0] cache_physical [0:3];
    reg [1:0] replace_cache;
    reg raw_hit;
    reg [1:0] raw_index;
    wire [21:0] distance_to_base [0:3];
    for (genvar j=0; j<4; j=j+1) begin : distances
        reg [21:0] delta;
        wire [21:0] diff = {1'b0, logical_offset} - cache_logical[j];
        always @(posedge clk) delta <= diff;
        assign distance_to_base[j] = IS_STAGED ? delta : diff;
    end
    integer e;
    always @* begin
        raw_hit = 0;
        raw_index = 0;
        for (e = 3; e >= 0; e = e-1)
            if (cache_tag[e] == translating_tag && {1'b0, logical_offset} >= cache_logical[e] &&
                distance_to_base[e] < cache_length[e]) begin
                raw_hit = 1;
                raw_index = 2'(e);
            end
    end
    wire d_hit = raw_hit;
    reg q_hit;
    always @(posedge clk) q_hit <= d_hit;
    wire hit = IS_SPLIT ? 1'b0 : IS_STAGED ? q_hit : d_hit;
    wire [1:0] d_hit_index = raw_index;
    reg [1:0] q_hit_index;
    always @(posedge clk) q_hit_index <= d_hit_index;
    wire [1:0] hit_index = IS_STAGED ? q_hit_index : d_hit_index;
    wire [21:0] d_segment_length = (22'(translating_pages_minus_one[segment_index*FRAME_INDEX +: FRAME_INDEX]) + 22'd1) << PAGE_SHIFT;
    reg [21:0] q_segment_length;
    always @(posedge clk) q_segment_length <= d_segment_length;
    wire [21:0] segment_length = IS_STAGED ? q_segment_length : d_segment_length;
    wire [21:0] d_span_logical = hit ? cache_logical[hit_index] : segment_logical;
    reg [21:0] q_span_logical;
    always @(posedge clk) q_span_logical <= d_span_logical;
    wire [21:0] span_logical = IS_SPLIT ? segment_logical : IS_STAGED ? q_span_logical : d_span_logical;
    wire [21:0] d_span_length = hit ? cache_length[hit_index] : segment_length;
    reg [21:0] q_span_length;
    always @(posedge clk) q_span_length <= d_span_length;
    wire [21:0] span_length = IS_SPLIT ? segment_length : IS_STAGED ? q_span_length : d_span_length;
    wire [20:0] d_span_physical = hit ? cache_physical[hit_index] :
                              {translating_first[segment_index*FRAME_INDEX +: FRAME_INDEX], {PAGE_SHIFT{1'b0}}};
    reg [20:0] q_span_physical;
    always @(posedge clk) q_span_physical <= d_span_physical;
    wire [20:0] span_physical = IS_STAGED ? q_span_physical : d_span_physical;
    wire [21:0] d_span_skip = {1'b0, logical_offset} - span_logical;
    reg [21:0] q_span_skip;
    always @(posedge clk) q_span_skip <= d_span_skip;
    wire [21:0] span_skip = IS_STAGED ? q_span_skip : d_span_skip;
    wire [21:0] d_span_left = span_length - span_skip;
    reg [21:0] q_span_left;
    always @(posedge clk) q_span_left <= d_span_left;
    wire [21:0] span_left = IS_STAGED ? q_span_left : d_span_left;
    wire [21:0] d_take_bytes = pending_bytes < span_left ? pending_bytes : span_left;
    reg [21:0] q_take_bytes;
    always @(posedge clk) q_take_bytes <= d_take_bytes;
    wire [21:0] take_bytes = IS_STAGED ? q_take_bytes : d_take_bytes;
    wire accept_pin = !translating && (!core_translation_valid || in_translation_ready) && total_pins < 7'(PIN_LIMIT) &&
                       !(in_close_valid && close_slot == pin_slot);
    wire stream_ready, stream_valid;
    assign translation_valid = IS_STREAM ? stream_valid : core_translation_valid && (!IS_STAGED || !translation_consumed);
    assign pin_ready = (IS_STREAM ? stream_ready : (access_issue && !translating &&
                       (!core_translation_valid || translation_ready) && total_pins < 7'(PIN_LIMIT))) &&
                       !(close_valid && close_handle[21 +: SLOT_INDEX] == pin_handle[21 +: SLOT_INDEX]);
    wire d_pin_fire = in_pin_valid && accept_pin;
    reg q_pin_fire;
    always @(posedge clk) q_pin_fire <= d_pin_fire;
    wire pin_fire = IS_STAGED ? q_pin_fire : d_pin_fire;
    wire d_start_pin = pin_fire && good_pin;
    reg q_start_pin;
    always @(posedge clk) q_start_pin <= d_start_pin;
    wire start_pin = IS_STAGED ? q_start_pin : d_start_pin;
    wire d_end_pin = in_unpin_valid && good_unpin;
    reg q_end_pin;
    always @(posedge clk) q_end_pin <= d_end_pin;
    wire end_pin = IS_STAGED ? q_end_pin : d_end_pin;

    wire [GENERATION_BITS-1:0] d_desc_version = generation[descriptor_slot];
    reg [GENERATION_BITS-1:0] q_desc_version;
    always @(posedge clk) q_desc_version <= d_desc_version;
    wire [GENERATION_BITS-1:0] desc_version = IS_STAGED ? q_desc_version : d_desc_version;
    wire [20:0] d_ext_end = end_byte[extension_slot];
    reg [20:0] q_ext_end;
    always @(posedge clk) q_ext_end <= d_ext_end;
    wire [20:0] ext_end = IS_STAGED ? q_ext_end : d_ext_end;
    wire d_invalid_desc = in_descriptor_bytes == 0 || in_descriptor_bytes > 22'd2097152 || in_descriptor_segments == 0 ||
                    (in_descriptor_borrow && (mode != CHECK || index >= req_count ||
                     is_extension || protected_entries == 0)) ||
                    (index < req_count && !is_extension && (&desc_version)) ||
                    (is_extension && (index >= req_count || mode != CHECK ||
                     in_descriptor_use != OUTPUT_OBJECT || object_use[extension_slot] != OUTPUT_OBJECT ||
                     !valid_descriptor_extend || closing[extension_slot] ||
                     extended_slots[extension_slot] || in_descriptor_extend[20:0] != 0 ||
                     ext_end[PAGE_SHIFT-1:0] != {PAGE_SHIFT{1'b1}} || in_descriptor_bytes[PAGE_SHIFT-1:0] != 0 ||
                     ({2'b0, ext_end} + {1'b0, in_descriptor_bytes} >= 23'd2097152)));
    reg q_invalid_desc;
    always @(posedge clk) q_invalid_desc <= d_invalid_desc;
    wire invalid_desc = IS_STAGED ? q_invalid_desc : d_invalid_desc;
    wire [PAGE_COUNT_BITS:0] d_margin_sum = (mode == CLAIM ? {(PAGE_COUNT_BITS+1){1'b0}} : {1'b0, page_margin} +
                              {1'b0, protected_page_count} - {1'b0, trial_borrowed_pages});
    reg [PAGE_COUNT_BITS:0] q_margin_sum;
    always @(posedge clk) q_margin_sum <= d_margin_sum;
    wire [PAGE_COUNT_BITS:0] margin_sum = IS_STAGED ? q_margin_sum : d_margin_sum;
    wire d_insufficient_pages = (in_descriptor_borrow && descriptor_pages > protected_page_count - trial_borrowed_pages) ||
                             {1'b0, trial_frames} + (in_descriptor_borrow ? {(PAGE_COUNT_BITS+1){1'b0}} : {1'b0, descriptor_pages}) +
                             margin_sum > {1'b0, TOTAL_PAGES};
    reg q_insufficient_pages;
    always @(posedge clk) q_insufficient_pages <= d_insufficient_pages;
    wire insufficient_pages = IS_STAGED ? q_insufficient_pages : d_insufficient_pages;
    wire [GENERATION_BITS-1:0] d_prev_version = generation[slot];
    reg [GENERATION_BITS-1:0] q_prev_version;
    always @(posedge clk) q_prev_version <= d_prev_version;
    wire [GENERATION_BITS-1:0] prev_version = IS_STAGED ? q_prev_version : d_prev_version;
    wire [20:0] d_prev_end = end_byte[descriptor_slot];
    reg [20:0] q_prev_end;
    always @(posedge clk) q_prev_end <= d_prev_end;
    wire [20:0] prev_end = IS_STAGED ? q_prev_end : d_prev_end;
    wire [3:0] d_prev_count = run_count[descriptor_slot];
    reg [3:0] q_prev_count;
    always @(posedge clk) q_prev_count <= d_prev_count;
    wire [3:0] prev_count = IS_STAGED ? q_prev_count : d_prev_count;
    wire [SLOT_INDEX-1:0] d_write_slot = direct_read ? descriptor_slot : tx_slot[BATCH_INDEX'(commit_index)];
    reg [SLOT_INDEX-1:0] q_write_slot;
    always @(posedge clk) q_write_slot <= d_write_slot;
    wire [SLOT_INDEX-1:0] write_slot = IS_STAGED ? q_write_slot : d_write_slot;
    wire [FRAME_INDEX-1:0] d_first_pick = best_first[SEGMENT_INDEX'(picked)];
    reg [FRAME_INDEX-1:0] q_first_pick;
    always @(posedge clk) q_first_pick <= d_first_pick;
    wire [FRAME_INDEX-1:0] first_pick = IS_STAGED ? q_first_pick : d_first_pick;
    wire [PAGE_COUNT_BITS-1:0] d_pick_end = {1'b0,first_pick} + take_pages;
    reg [PAGE_COUNT_BITS-1:0] q_pick_end;
    always @(posedge clk) q_pick_end <= d_pick_end;
    wire [PAGE_COUNT_BITS-1:0] pick_end = IS_STAGED ? q_pick_end : d_pick_end;
    wire [FRAMES-1:0] d_pick_mask = page_range({1'b0,first_pick},
                                               pick_end);
    reg [FRAMES-1:0] q_pick_mask;
    always @(posedge clk) q_pick_mask <= d_pick_mask;
    wire [FRAMES-1:0] pick_mask = IS_STAGED ? q_pick_mask : d_pick_mask;
    wire [GENERATION_BITS-1:0] d_next_version = prev_version + GENERATION_BITS'(!extending);
    reg [GENERATION_BITS-1:0] q_next_version;
    always @(posedge clk) q_next_version <= d_next_version;
    wire [GENERATION_BITS-1:0] next_version = IS_STAGED ? q_next_version : d_next_version;
    wire [20:0] d_new_end = 21'(extension_offset + object_bytes - 1'b1);
    reg [20:0] q_new_end;
    always @(posedge clk) q_new_end <= d_new_end;
    wire [20:0] new_end = IS_STAGED ? q_new_end : d_new_end;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_desc_first = run_first[descriptor_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_desc_first;
    always @(posedge clk) q_desc_first <= d_desc_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] desc_first = IS_STAGED ? q_desc_first : d_desc_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_desc_lengths = run_pages_minus_one[descriptor_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_desc_lengths;
    always @(posedge clk) q_desc_lengths <= d_desc_lengths;
    wire [SEGMENTS*FRAME_INDEX-1:0] desc_lengths = IS_STAGED ? q_desc_lengths : d_desc_lengths;
    wire d_retire_protected = protected_frames[retire_frame];
    reg q_retire_protected;
    always @(posedge clk) q_retire_protected <= d_retire_protected;
    wire retire_protected = IS_STAGED ? q_retire_protected : d_retire_protected;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_pin_first = run_first[pin_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_pin_first;
    always @(posedge clk) if (IS_STREAM || !IS_SPLIT || access_phase[1]) q_pin_first <= d_pin_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] pin_first = IS_STAGED ? q_pin_first : d_pin_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_pin_lengths = run_pages_minus_one[pin_slot];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_pin_lengths;
    always @(posedge clk) if (IS_STREAM || !IS_SPLIT || access_phase[1]) q_pin_lengths <= d_pin_lengths;
    wire [SEGMENTS*FRAME_INDEX-1:0] pin_lengths = IS_STAGED ? q_pin_lengths : d_pin_lengths;
    wire [6:0] d_pin_inc = pins[pin_slot] + 1'b1;
    reg [6:0] q_pin_inc;
    always @(posedge clk) q_pin_inc <= d_pin_inc;
    wire [6:0] pin_inc = IS_STAGED ? q_pin_inc : d_pin_inc;
    wire [6:0] d_pin_dec = unpin_count - 1'b1;
    reg [6:0] q_pin_dec;
    always @(posedge clk) q_pin_dec <= d_pin_dec;
    wire [6:0] pin_dec = IS_STAGED ? q_pin_dec : d_pin_dec;
    wire [20:0] d_trans_addr = span_physical + span_skip[20:0];
    reg [20:0] q_trans_addr;
    always @(posedge clk) q_trans_addr <= d_trans_addr;
    wire [20:0] trans_addr = IS_STAGED ? q_trans_addr : d_trans_addr;
    wire d_trans_done = take_bytes == pending_bytes;
    reg q_trans_done;
    always @(posedge clk) q_trans_done <= d_trans_done;
    wire trans_done = IS_STAGED ? q_trans_done : d_trans_done;
    wire [20:0] d_trans_next = logical_offset + take_bytes[20:0];
    reg [20:0] q_trans_next;
    always @(posedge clk) q_trans_next <= d_trans_next;
    wire [20:0] trans_next = IS_STAGED ? q_trans_next : d_trans_next;
    wire [21:0] d_trans_pending = pending_bytes - take_bytes;
    reg [21:0] q_trans_pending;
    always @(posedge clk) q_trans_pending <= d_trans_pending;
    wire [21:0] trans_pending = IS_STAGED ? q_trans_pending : d_trans_pending;
    wire d_trans_found = hit || span_skip < span_length;
    reg q_trans_found;
    always @(posedge clk) q_trans_found <= d_trans_found;
    wire trans_found = IS_STAGED ? q_trans_found : d_trans_found;
    // Reuse the single-page encoder in parallel with the descriptor checks.
    // The allocator owns the bitmap until this transaction publishes.
    reg [WORD_INDEX-1:0] direct_word;
    always @(posedge clk) direct_word <= first_word(nonempty_words(~allocation_mask));
    wire [WORD_INDEX-1:0] select_word = direct_read ? direct_word : free_word;
    wire [63:0] d_single_bits = ~allocation_mask[{select_word,6'b0} +: 64];
    reg [63:0] q_single_bits;
    always @(posedge clk) q_single_bits <= d_single_bits;
    wire [63:0] single_bits = IS_STAGED ? q_single_bits : d_single_bits;
    wire [5:0] d_single_index = first_in_word(single_bits);
    reg [5:0] q_single_index;
    always @(posedge clk) q_single_index <= d_single_index;
    wire [5:0] single_index = IS_STAGED ? q_single_index : d_single_index;
    wire [FRAME_INDEX-1:0] direct_frame = {direct_word, single_index};
    reg [FRAMES-1:0] direct_bit;
    reg [SLOTS-1:0] direct_entry;
    reg direct_eligible;
    always @(posedge clk) begin
        direct_bit <= FRAMES'(1) << direct_frame;
        direct_entry <= SLOTS'(1) << descriptor_slot;
        direct_eligible <= mode == CHECK && req_count == 1 && trial_count == 1 &&
                           expected_new_entries == 1 && !is_extension && !in_descriptor_borrow &&
                           descriptor_pages == 1 && !(&trial_slots) && !insufficient_pages;
    end
    wire direct_commit = direct_read && direct_eligible && !invalid_desc && in_descriptor_valid;
    // Both paths feed the same registered directory write bus.
    wire [63:0] d_write_handle = direct_read ? handle(descriptor_slot, desc_version + 1'b1) : tx_handle[BATCH_INDEX'(commit_index)];
    reg [63:0] q_write_handle;
    always @(posedge clk) q_write_handle <= d_write_handle;
    wire [63:0] write_handle = IS_STAGED ? q_write_handle : d_write_handle;
    wire [20:0] d_old_limit = end_byte[write_slot];
    reg [20:0] q_old_limit;
    always @(posedge clk) q_old_limit <= d_old_limit;
    wire [20:0] old_limit = IS_STAGED ? q_old_limit : d_old_limit;
    reg end_of_run;
    always @(posedge clk) end_of_run <= retire_pages == 0;
    wire last_page = IS_SPLIT ? end_of_run : retire_pages == 0;
    wire d_reclaimed = retire && last_page && retire_index == 0;
    reg q_reclaimed;
    always @(posedge clk) q_reclaimed <= d_reclaimed;
    wire reclaimed = IS_SPLIT ? d_reclaimed : IS_STAGED ? q_reclaimed : d_reclaimed;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_write_first = direct_read ? (SEGMENTS*FRAME_INDEX)'(direct_frame) : tx_first[BATCH_INDEX'(commit_index)];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_write_first;
    always @(posedge clk) q_write_first <= d_write_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] write_first = IS_STAGED ? q_write_first : d_write_first;
    wire [SEGMENTS*FRAME_INDEX-1:0] d_write_pages_minus_one = direct_read ? '0 : tx_pages_minus_one[BATCH_INDEX'(commit_index)];
    reg [SEGMENTS*FRAME_INDEX-1:0] q_write_pages_minus_one;
    always @(posedge clk) q_write_pages_minus_one <= d_write_pages_minus_one;
    wire [SEGMENTS*FRAME_INDEX-1:0] write_pages_minus_one = IS_STAGED ? q_write_pages_minus_one : d_write_pages_minus_one;
    wire [20:0] d_write_end = direct_read ? in_descriptor_bytes[20:0] - 1'b1 : tx_end[BATCH_INDEX'(commit_index)];
    reg [20:0] q_write_end;
    always @(posedge clk) q_write_end <= d_write_end;
    wire [20:0] write_end = IS_STAGED ? q_write_end : d_write_end;
    wire [3:0] d_write_count = direct_read ? 4'd1 : tx_count[BATCH_INDEX'(commit_index)];
    reg [3:0] q_write_count;
    always @(posedge clk) q_write_count <= d_write_count;
    wire [3:0] write_count = IS_STAGED ? q_write_count : d_write_count;
    wire [2:0] d_write_use = direct_read ? in_descriptor_use : tx_use[BATCH_INDEX'(commit_index)];
    reg [2:0] q_write_use;
    always @(posedge clk) q_write_use <= d_write_use;
    wire [2:0] write_use = IS_STAGED ? q_write_use : d_write_use;
    wire d_reserve_fire = in_reserve_valid && accept_reserve;
    reg q_reserve_fire;
    always @(posedge clk) q_reserve_fire <= d_reserve_fire;
    wire reserve_fire = IS_STAGED ? q_reserve_fire : d_reserve_fire;
    wire d_pick_finished = take_pages == remaining;
    reg q_pick_finished;
    always @(posedge clk) q_pick_finished <= d_pick_finished;
    wire pick_finished = IS_STAGED ? q_pick_finished : d_pick_finished;
    wire d_pick_fail = picked == segment_limit || take_pages == 0;
    reg q_pick_fail;
    always @(posedge clk) q_pick_fail <= d_pick_fail;
    wire pick_fail = IS_STAGED ? q_pick_fail : d_pick_fail;
    wire [21:0] d_extend_bytes = {1'b0,prev_end} + 1'b1;
    reg [21:0] q_extend_bytes;
    always @(posedge clk) q_extend_bytes <= d_extend_bytes;
    wire [21:0] extend_bytes = IS_STAGED ? q_extend_bytes : d_extend_bytes;
    wire [FRAME_INDEX-1:0] d_merged_length = tail_length + take_pages[FRAME_INDEX-1:0];
    reg [FRAME_INDEX-1:0] q_merged_length;
    always @(posedge clk) q_merged_length <= d_merged_length;
    wire [FRAME_INDEX-1:0] merged_length = IS_STAGED ? q_merged_length : d_merged_length;
    wire [PAGE_COUNT_BITS-1:0] d_next_used = used_frames + trial_frames - (TOTAL_PAGES - protected_page_count);
    reg [PAGE_COUNT_BITS-1:0] q_next_used;
    always @(posedge clk) q_next_used <= d_next_used;
    wire [PAGE_COUNT_BITS-1:0] next_used = IS_STAGED ? q_next_used : d_next_used;
    wire d_scan_fit = scan_length >= allocation_pages;
    reg q_scan_fit;
    always @(posedge clk) q_scan_fit <= d_scan_fit;
    wire scan_fit = IS_STAGED ? q_scan_fit : d_scan_fit;
    // First-run forwarding overlaps bounds checking and directory read.
    // A cross-run request uses the captured run vector and a serial walker.

    reg first_fits, first_fits_q;
    reg [20:0] first_address;
    always @(posedge clk) begin

        first_fits <= captured_end <= ((23'(pin_lengths[FRAME_INDEX-1:0]) + 23'd1) << PAGE_SHIFT);
        first_fits_q <= first_fits;
        first_address <= {pin_first[FRAME_INDEX-1:0], {PAGE_SHIFT{1'b0}}} + in_pin_handle[20:0];
    end
    // FULLY_PIPELINED: one request per clock, fixed five-cycle response latency.
    // S0 holds all three input ports and the publication/close flags.
    // S1 reads the directory. S2 forms page-aligned exclusive boundaries.
    // S3 clips the request. S4 computes physical spans. S5 commits references
    // in order and enqueues one compact response, including on a bad pin.
    reg [4:0] p_valid, c_valid, u_valid;
    reg [SLOTS-1:0] p_sel [1:4], c_sel [1:4], u_sel [1:4];
    reg [GENERATION_BITS-1:0] p_gen, c_gen, u_gen;
    reg p_live, c_live, u_live, p_match, c_match, u_match;
    reg p_ok3, c_ok3, u_ok3, p_ok4, c_ok4, u_ok4;
    reg [20:0] offset1, offset2;
    reg [22:0] end2;
    reg [SEGMENTS*FRAME_INDEX-1:0] bases2;
    reg [PAGE_COUNT_BITS-1:0] boundary [0:SEGMENTS];
    reg [21:0] left3 [0:SEGMENTS-1], right3 [0:SEGMENTS-1];
    reg [FRAME_INDEX-1:0] relocation3 [0:SEGMENTS-1];
    reg [SEGMENTS-1:0] present4;
    reg [20:0] address4 [0:SEGMENTS-1];
    reg [21:0] length4 [0:SEGMENTS-1];
    integer lane, j;
    // Keep prefix operands in carry-save form until the final addition.
    // The extra operand converts all included minus-one fields to pages.
    localparam integer W = PAGE_COUNT_BITS;
    function automatic [2*W-1:0] compress3(input [W-1:0] a, b, c);
        reg [W-1:0] carry;
        begin
            carry = (a & b) | ((a ^ b) & c);
            compress3 = {carry << 1, a ^ b ^ c};
        end
    endfunction
    wire [W-1:0] prefix [0:SEGMENTS-1];
    for (genvar n=0; n<SEGMENTS; n=n+1) begin : prefixes
        wire [W-1:0] x [0:8];
        for (genvar t=0; t<8; t=t+1) begin : operands
            if (t<=n) assign x[t] = W'(pin_lengths[t*FRAME_INDEX +: FRAME_INDEX]);
            else assign x[t] = 0;
        end
        assign x[8] = W'(n+1);
        wire [W-1:0] a [0:5], b [0:3], c [0:1], f [0:1];
        assign {a[0],a[1]} = compress3(x[0],x[1],x[2]);
        assign {a[2],a[3]} = compress3(x[3],x[4],x[5]);
        assign {a[4],a[5]} = compress3(x[6],x[7],x[8]);
        assign {b[0],b[1]} = compress3(a[0],a[2],a[4]);
        assign {b[2],b[3]} = compress3(a[1],a[3],a[5]);
        assign {c[0],c[1]} = compress3(b[0],b[1],b[2]);
        assign {f[0],f[1]} = compress3(c[0],c[1],b[3]);
        assign prefix[n] = f[0] + f[1];
    end
    always @(posedge clk) begin
        if (!rst_n) begin
            p_valid <= 0;
            c_valid <= 0;
            u_valid <= 0;
        end else begin
            p_valid <= {p_valid[3:0],pin_valid && pin_ready};
            c_valid <= {c_valid[3:0],close_valid};
            u_valid <= {u_valid[3:0],unpin_valid};
        end
        p_sel[1] <= SLOTS'(1) << pin_slot;
        c_sel[1] <= SLOTS'(1) << close_slot;
        u_sel[1] <= SLOTS'(1) << unpin_slot;
        for (j=2; j<=4; j=j+1) begin
            p_sel[j] <= p_sel[j-1];
            c_sel[j] <= c_sel[j-1];
            u_sel[j] <= u_sel[j-1];
        end
        p_gen <= in_pin_handle[62 -: GENERATION_BITS];
        c_gen <= in_close_handle[62 -: GENERATION_BITS];
        u_gen <= in_unpin_handle[62 -: GENERATION_BITS];
        p_live <= in_pin_handle[63] && in_pin_bytes != 0 && 8'(pin_slot) < 8'(SLOTS)
                  && at_access[pin_slot] && !was_closing[pin_slot];
        c_live <= in_close_handle[63] && in_close_handle[20:0] == 0 && 8'(close_slot) < 8'(SLOTS)
                  && at_access[close_slot] && !was_closing[close_slot];
        u_live <= in_unpin_handle[63] && 8'(unpin_slot) < 8'(SLOTS) && at_access[unpin_slot];
        p_match <= p_live && pin_version == p_gen;
        c_match <= c_live && close_version == c_gen;
        u_match <= u_live && unpin_version == u_gen;
        p_ok3 <= p_match && end2 <= {2'b0,pin_visible_end} + 23'd1;
        c_ok3 <= c_match;
        u_ok3 <= u_match;
        p_ok4 <= p_ok3;
        c_ok4 <= c_ok3;
        u_ok4 <= u_ok3;
        offset1 <= in_pin_handle[20:0];
        offset2 <= offset1;
        end2 <= captured_end;
        bases2 <= pin_first;
        // Unused minus-one fields are zero, adding one page per spare lane.
        // The count has one extra bit. The byte bound excludes spare lanes.
        boundary[0] <= 0;
        for (lane=0; lane<SEGMENTS; lane=lane+1) begin
            boundary[lane+1] <= prefix[lane];
            left3[lane] <= {1'b0,offset2} > {boundary[lane],{PAGE_SHIFT{1'b0}}}
                         ? {1'b0,offset2} : {boundary[lane],{PAGE_SHIFT{1'b0}}};
            right3[lane] <= end2[21:0] < {boundary[lane+1],{PAGE_SHIFT{1'b0}}}
                          ? end2[21:0] : {boundary[lane+1],{PAGE_SHIFT{1'b0}}};
            relocation3[lane] <= bases2[lane*FRAME_INDEX +: FRAME_INDEX] - boundary[lane][FRAME_INDEX-1:0];
            present4[lane] <= left3[lane] < right3[lane];
            address4[lane] <= left3[lane][20:0] + {relocation3[lane],{PAGE_SHIFT{1'b0}}};
            length4[lane] <= right3[lane] - left3[lane];
        end
    end

    // Intersections form a consecutive subsequence. Shift off the unused
    // leading lanes and keep the physical order in logical address space.
    reg [3:0] span_count;
    // Select whole lanes, avoiding a variable bit shift by 21/22 times
    // a late priority index. An empty intersection selects no data.
    wire [SEGMENTS-1:0] first_hit;
    for (genvar n=0; n<SEGMENTS; n=n+1) begin : first_span
        assign first_hit[n] = present4[n] && !(|(present4 & (SEGMENTS'(1 << n)-1'b1)));
    end
    reg [SEGMENTS*21-1:0] aligned_addresses;
    reg [SEGMENTS*22-1:0] aligned_lengths;
    reg [SEGMENTS*21-1:0] packed_addresses;
    reg [SEGMENTS*22-1:0] packed_lengths;
    integer k;
    always @* begin
        span_count = 0;
        packed_addresses = 0;
        packed_lengths = 0;
        for (k=SEGMENTS-1; k>=0; k=k-1) begin
            if (present4[k]) begin
                span_count = span_count + 1'b1;
                packed_addresses[k*21 +: 21] = address4[k];
                packed_lengths[k*22 +: 22] = length4[k];
            end
        end
    end
    wire [SLOTS-1:0] has_pin;
    for (genvar x=0; x<SLOTS; x=x+1) assign has_pin[x] = |pins[x];
    wire stream_pin_ok = p_ok4 && !(|(p_sel[4] & closing));
    wire stream_close_ok = c_ok4 && !(|(c_sel[4] & closing));
    wire stream_unpin_ok = u_ok4 && |(u_sel[4] & has_pin);
    wire [SLOTS-1:0] increments = p_sel[4] & {SLOTS{p_valid[4] && p_ok4}} & ~closing;
    wire [SLOTS-1:0] decrements = u_sel[4] & {SLOTS{u_valid[4] && u_ok4}} & has_pin;

    // Admission stops on a stalled head. At most six transactions including
    // that head can remain, so an eight-entry ring never laps its reader.
    localparam integer RESPONSE_BITS = 5 + SEGMENTS*43;
    reg [RESPONSE_BITS-1:0] responses [0:7];
    reg [2:0] put_response, get_response;
    assign stream_valid = put_response != get_response;
    assign stream_ready = (!stream_valid || translation_ready) && total_pins < 7'(PIN_LIMIT);
    integer shift;
    always @* begin
        aligned_addresses = 0;
        aligned_lengths = 0;
        for (shift=0; shift<SEGMENTS; shift=shift+1) begin
            aligned_addresses = aligned_addresses |
                ({SEGMENTS*21{first_hit[shift]}} & (packed_addresses >> (shift*21)));
            aligned_lengths = aligned_lengths |
                ({SEGMENTS*22{first_hit[shift]}} & (packed_lengths >> (shift*22)));
        end
    end
    always @(posedge clk) begin
        if (!rst_n) begin
            put_response <= 0;
            get_response <= 0;
        end else if (IS_STREAM) begin
            if (p_valid[4]) begin
                responses[put_response] <= {!stream_pin_ok, stream_pin_ok ? span_count : 4'd0,
                                            aligned_addresses, aligned_lengths};
                put_response <= put_response + 1'b1;
            end
            if (stream_valid && translation_ready) get_response <= get_response + 1'b1;
        end
    end
    assign {translation_error,translation_count,translation_addresses,translation_bytes} =
        IS_STREAM ? responses[get_response] : {legacy_error,legacy_count,legacy_addresses,legacy_bytes};

    integer i;
    wire [SEGMENTS-1:0] outranks;
    wire [SEGMENTS-1:0] shift_down = outranks << 1;
    for (genvar k=0; k<SEGMENTS; k=k+1) begin : rank
        wire longer = scan_length > best_pages[k];
        reg longer_q;
        always @(posedge clk) longer_q <= longer;
        assign outranks[k] = IS_STAGED ? longer_q : longer;
    end
    reg [BATCH_INDEX-1:0] tx;
    always @* tx = BATCH_INDEX'(index);
    always @(posedge clk) begin
        if (!rst_n) begin
            state <= IDLE;
            busy <= 0;
            protected_frames <= 0;
            protected_entries <= 0;
            protected_page_count <= 0;
            borrowed_pages <= 0;
            active <= 0;
            closing <= 0;
            used_frames <= 0;
            used_entries <= 0;
            core_grant_valid <= 0;
            grant_handles <= 0;
            grant_status <= GRANTED;
            core_free_valid <= 0;
            free_frame <= 0;
            core_free_directory <= 0;
            core_close_error <= 0;
            core_unpin_error <= 0;
            translating <= 0;
            total_pins <= 0;
            committed_slots <= 0;
            translating_tag <= 0;
            core_translation_valid <= 0;
            legacy_error <= 0;
            legacy_count <= 0;
            legacy_addresses <= 0;
            legacy_bytes <= 0;
            replace_cache <= 0;
            for (i = 0; i < SLOTS; i = i+1) begin
                pins[i] <= 0;
                generation[i] <= 0;
                run_count[i] <= 0;
            end
            for (i = 0; i < 4; i = i+1) begin
                cache_tag[i] <= 0;
                cache_logical[i] <= 0;
                cache_length[i] <= 0;
            end
        end else begin
          if (advance) begin
            core_free_valid <= retire;
            core_free_directory <= reclaimed;
            if (in_grant_ready || (IS_STAGED && (grant_consumed || grant_ready))) core_grant_valid <= 0;


            if (retire) begin
                free_frame <= retire_frame;
                if (SINGLE_PAGE_COMMIT) busy <= busy & ~return_bit;
                else busy[retire_frame] <= 0;
                used_frames <= used_frames - 1'b1;
                if (retire_protected) borrowed_pages <= borrowed_pages - 1'b1;
                if (!last_page) begin
                    if (!IS_SPLIT) for (i = 0; i < SEGMENTS; i = i+1)
                        if (retire_index == 4'(i))
                            run_pages_minus_one[retire_slot][i*FRAME_INDEX +: FRAME_INDEX] <= retire_pages - 1'b1;
                end else begin
                    run_count[retire_slot] <= retire_index;
                    if (retire_index == 0) begin
                        if (SINGLE_PAGE_COMMIT) active <= active & ~return_entry;
                        else active[retire_slot] <= 0;
                        closing[retire_slot] <= 0;
                        used_entries <= used_entries - 1'b1;
                    end
                end
            end

          end
          if (IS_STREAM) begin
            core_close_error <= c_valid[4] && !stream_close_ok;
            core_unpin_error <= u_valid[4] && !stream_unpin_ok;
            // Reserve a credit on entry and refund failed validations.
            total_pins <= total_pins + 7'(pin_valid && pin_ready)
                          - 7'(p_valid[4] && !stream_pin_ok) - 7'(u_valid[4] && stream_unpin_ok);
            for (i=0; i<SLOTS; i=i+1) begin
                if (c_valid[4] && c_ok4 && c_sel[4][i] && !closing[i]) closing[i] <= 1;
                if (increments[i] != decrements[i])
                    pins[i] <= increments[i] ? pins[i] + 1'b1 : pins[i] - 1'b1;
            end
          end else if (access_write) begin
            if (in_translation_ready || (IS_STAGED && (translation_consumed || translation_ready))) core_translation_valid <= 0;
            core_close_error <= in_close_valid && !good_close;
            core_unpin_error <= in_unpin_valid && !good_unpin;
            if (in_close_valid && good_close) closing[close_slot] <= 1;
            if (start_pin && (!end_pin || pin_slot != unpin_slot))
                pins[pin_slot] <= pin_inc;
            if (end_pin && (!start_pin || pin_slot != unpin_slot))
                pins[unpin_slot] <= pin_dec;
            if (start_pin != end_pin)
                total_pins <= start_pin ? total_pins + 1'b1 : total_pins - 1'b1;

            if (pin_fire) begin
                legacy_count <= 0;
                legacy_error <= !good_pin;
                if (!good_pin) begin
                    core_translation_valid <= 1;
                end else if (IS_SPLIT && first_fits_q) begin
                    legacy_addresses[20:0] <= first_address;
                    legacy_bytes[21:0] <= in_pin_bytes;
                    legacy_count <= 1;
                    core_translation_valid <= 1;
                end else begin
                    translating <= 1;
                    translating_first <= pin_first;
                    translating_pages_minus_one <= pin_lengths;
                    translating_tag <= in_pin_handle[63:21];
                    logical_offset <= in_pin_handle[20:0];
                    pending_bytes <= in_pin_bytes;
                    segment_logical <= 0;
                    segment_index <= 0;
                end
            end
            if (translating) begin
                if (trans_found) begin
                    for (i = 0; i < SEGMENTS; i = i+1)
                        if (legacy_count == 4'(i)) begin
                            legacy_addresses[i*21 +: 21] <= trans_addr;
                            legacy_bytes[i*22 +: 22] <= take_bytes;
                        end
                    legacy_count <= legacy_count + 1'b1;
                    if (!hit) begin
                        cache_tag[replace_cache] <= translating_tag;
                        cache_logical[replace_cache] <= segment_logical;
                        cache_length[replace_cache] <= segment_length;
                        cache_physical[replace_cache] <= span_physical;
                        replace_cache <= replace_cache + 1'b1;
                    end
                    logical_offset <= trans_next;
                    pending_bytes <= trans_pending;
                    segment_logical <= 0;
                    segment_index <= 0;
                    if (trans_done) begin
                        translating <= 0;
                        core_translation_valid <= 1;
                    end
                end else begin
                    segment_logical <= segment_logical + segment_length;
                    segment_index <= segment_index + 1'b1;
                end
            end

          end
            if (advance && (state == COMMIT || direct_commit)) begin
                generation[write_slot] <=
                    write_handle[62 -: GENERATION_BITS];
                end_byte[write_slot] <= write_end;
                object_use[write_slot] <= write_use;
                run_count[write_slot] <= write_count;
                run_first[write_slot] <= write_first;
                run_pages_minus_one[write_slot] <= write_pages_minus_one;
            end
            if (advance) case (state)
            IDLE: if (reserve_fire && (!IS_SPLIT || !draining)) begin
                req_count <= in_reserve_count;
                expected_new_entries <= in_reserve_new_count;
                trial_count <= in_reserve_count + in_progress_count;
                mode <= in_reserve_mode;
                page_reserve <= in_page_headroom;
                mandatory_margin <= protect_margin;
                trial <= in_reserve_mode == CLAIM ? ~protected_frames : busy;
                trial_frames <= in_reserve_mode == CLAIM ? TOTAL_PAGES - protected_page_count :
                                                       used_frames;
                trial_borrowed_pages <= borrowed_pages;
                trial_slots <= active;
                extended_slots <= 0;
                new_slots <= 0;
                new_entries <= 0;
                index <= 0;
                grant_handles <= 0;
                if (in_reserve_count == 0 || 6'(in_reserve_count) + 6'(in_progress_count) > 6'(BATCH) ||
                    in_reserve_new_count > in_reserve_count || in_reserve_mode == 3 ||
                    (in_reserve_mode == PROTECT && (protected_entries != 0 || in_progress_count == 0)) ||
                    (in_reserve_mode == CLAIM && (in_progress_count != 0 || protected_entries == 0 ||
                                               6'(in_reserve_count) != protected_entries))) begin
                    grant_status <= INVALID;
                    core_grant_valid <= 1;
                end else if (in_reserve_mode == CLAIM && borrowed_pages != 0) begin
                    grant_status <= PAGES;
                    core_grant_valid <= 1;
                end else if (required_entries > 9'(SLOTS)) begin
                    grant_status <= DIRECTORY;
                    core_grant_valid <= 1;
                end else state <= DESCRIPTOR;
            end
            DESCRIPTOR: if (in_descriptor_valid) begin
                if (invalid_desc) begin
                    state <= IDLE;
                    grant_status <= INVALID;
                    core_grant_valid <= 1;
                end else if (!is_extension && &trial_slots) begin
                    state <= IDLE;
                    grant_status <= DIRECTORY;
                    core_grant_valid <= 1;
                end else if (insufficient_pages) begin
                    state <= IDLE;
                    grant_status <= PAGES;
                    core_grant_valid <= 1;
                end else if (direct_commit) begin
                    // No later descriptor can fail. Commit the new directory
                    // entry, bitmap and grant together, with no bypass on pin.
                    active <= active | direct_entry;
                    busy <= busy | direct_bit;
                    used_entries <= used_entries + 1'b1;
                    used_frames <= used_frames + 1'b1;
                    grant_handles[63:0] <= write_handle;
                    grant_status <= GRANTED;
                    core_grant_valid <= 1;
                    state <= IDLE;
                end else begin
                    slot <= descriptor_slot;
                    allocation_pages <= descriptor_pages;
                    remaining <= descriptor_pages;
                    object_bytes <= in_descriptor_bytes;
                    usage <= in_descriptor_use;
                    borrowing <= in_descriptor_borrow;
                    extension_offset <= !is_extension ? 22'd0 : extend_bytes;
                    extending <= is_extension;
                    existing_runs <= !is_extension ? 4'd0 : prev_count;
                    segment_limit <= !is_extension ?
                        (in_descriptor_segments < 4'(SEGMENTS) ? in_descriptor_segments : 4'(SEGMENTS)) :
                        4'(SEGMENTS) - prev_count;
                    tx_first[tx] <= !is_extension ? 0 : desc_first;
                    tx_pages_minus_one[tx] <= !is_extension ? 0 : desc_lengths;
                    if (is_extension) extended_slots[descriptor_slot] <= 1;
                    else trial_slots[descriptor_slot] <= 1;
                    picked <= 0;
                    merge_tail <= 0;
                    scan_cursor <= 0;
                    for (i = 0; i < SEGMENTS; i = i+1) begin
                        best_first[i] <= 0;
                        best_pages[i] <= 0;
                    end
                    state <= PREPARE;
                end
            end
            PREPARE: begin
                if (adjacent && (!IS_SPLIT || extending)) begin
                    best_first[0] <= tail_next[FRAME_INDEX-1:0];
                    best_pages[0] <= allocation_pages;
                    segment_limit <= 1;
                    merge_tail <= 1;
                    state <= PICK;
                end else if (allocation_pages == 1) begin
                    free_word <= first_word(nonempty_words(~allocation_mask));
                    state <= SINGLE;
                end else state <= SCAN;
            end
            SINGLE: begin
                best_first[0] <= {free_word, single_index};
                best_pages[0] <= 1;
                state <= PICK;
            end
            SCAN: begin
                if (scan_fit) begin
                    best_first[0] <= run_start[FRAME_INDEX-1:0];
                    best_pages[0] <= scan_length;
                    state <= PICK;
                end else if (run_start == TOTAL_PAGES) begin
                    state <= PICK;
                end else begin
                    scan_cursor <= run_end;
                    for (i = 0; i < SEGMENTS; i = i+1) begin
                        if (outranks[i] && !shift_down[i]) begin
                            best_first[i] <= run_start[FRAME_INDEX-1:0];
                            best_pages[i] <= scan_length;
                        end else if (outranks[i]) begin
                            best_first[i] <= best_first[i-1];
                            best_pages[i] <= best_pages[i-1];
                        end
                    end
                end
            end
            PICK: begin
                if (pick_fail) begin
                    state <= IDLE;
                    grant_status <= FRAGMENTED;
                    core_grant_valid <= 1;
                end else begin
                    trial <= trial | pick_mask;
                    for (i = 0; i < SEGMENTS; i = i+1) begin
                        if (merge_tail && merge_index == 4'(i))
                            tx_pages_minus_one[tx][i*FRAME_INDEX +: FRAME_INDEX] <= merged_length;
                        if (!merge_tail && append_index == 4'(i)) begin
                            tx_first[tx][i*FRAME_INDEX +: FRAME_INDEX] <= first_pick;
                            tx_pages_minus_one[tx][i*FRAME_INDEX +: FRAME_INDEX] <= take_pages[FRAME_INDEX-1:0] - 1'b1;
                        end
                    end
                    picked <= picked + 1'b1;
                    remaining <= remaining - take_pages;
                    if (pick_finished) state <= NEXT;
                end
            end
            NEXT: begin
                tx_slot[tx] <= slot;
                tx_merged[tx] <= merge_tail;
                tx_end[tx] <= new_end;
                tx_use[tx] <= usage;
                tx_count[tx] <= existing_runs + (merge_tail ? 4'd0 : picked);
                tx_handle[tx] <= handle(slot, next_version)
                                 | {42'b0, extension_offset};
                if (index < req_count && !extending) begin
                    new_entries <= new_entries + 1'b1;
                    new_slots[slot] <= 1;
                end
                if (borrowing) trial_borrowed_pages <= trial_borrowed_pages + allocation_pages;
                trial_frames <= trial_frames + allocation_pages;
                if (index+1'b1 == req_count) begin
                    candidate <= trial;
                    candidate_frames <= trial_frames + allocation_pages;
                end
                if (index+1'b1 == req_count &&
                    new_entries + (extending ? 7'd0 : 7'd1) != 7'(expected_new_entries)) begin
                    state <= IDLE;
                    grant_status <= INVALID;
                    core_grant_valid <= 1;
                end else if (index+1'b1 == trial_count) begin
                    commit_index <= 0;
                    state <= COMMIT;
                end else begin
                    index <= index + 1'b1;
                    state <= DESCRIPTOR;
                end
            end
            COMMIT: begin
                // Requests can overlap table writes to other objects. New handles are
                // published in the grant. An old handle retains its pre-extension limit.
                committed_slots[write_slot] <=
                    extended_slots[write_slot];
                visible_end[write_slot] <=
                    old_limit;
                grant_handles[commit_index*64 +: 64] <= write_handle;
                for (i = 0; i < 4; i = i+1)
                    if (tx_merged[BATCH_INDEX'(commit_index)] &&
                        cache_tag[i] == write_handle[63:21]) cache_tag[i] <= 0;
                commit_index <= commit_index + 1'b1;
                if (commit_index+1'b1 == req_count) state <= PUBLISH;
            end
            PUBLISH: begin
                active <= active | new_slots;
                committed_slots <= 0;
                used_entries <= used_entries + new_entries;
                if (mode == CLAIM) begin
                    busy <= busy | (trial & protected_frames);
                    used_frames <= next_used;
                    protected_frames <= 0;
                    protected_entries <= 0;
                    protected_page_count <= 0;
                end else begin
                    busy <= candidate;
                    used_frames <= candidate_frames;
                    borrowed_pages <= trial_borrowed_pages;
                    if (mode == PROTECT) begin
                        protected_frames <= trial & ~candidate;
                        protected_entries <= 6'(trial_count - req_count);
                        protected_page_count <= trial_frames - candidate_frames;
                    end
                end
                grant_status <= GRANTED;
                core_grant_valid <= 1;
                state <= IDLE;
            end
            default: state <= IDLE;
            endcase
        end
    end
endmodule

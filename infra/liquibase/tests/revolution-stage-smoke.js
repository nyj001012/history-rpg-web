const sources = db.getCollection("historical_sources");
const chapter = "ch1_revolution";
const stages = [
    "setup", "setup", "development", "development", "development", "development",
    "crisis", "crisis", "crisis", "climax", "resolution", "resolution",
];

function seedRevolutionSources() {
    sources.insertMany(stages.map((stage, index) => {
        const sequence = index + 1;
        const source = {
            chapter_id: chapter,
            source_id: "ch1_revolution_src_" + String(sequence).padStart(3, "0"),
            sequence,
            title: "Original title " + sequence,
        };
        if (sequence === 1) source.stage = stage;
        return source;
    }));
    sources.insertOne({chapter_id: "other", source_id: "unrelated", sequence: 1});
}

function assertRevolutionStages(applied) {
    const rows = sources.find({chapter_id: chapter}).sort({sequence: 1}).toArray();
    assert.strictEqual(stages.length, rows.length);
    rows.forEach((row, index) => {
        assert.strictEqual("Original title " + (index + 1), row.title);
        if (applied || index === 0) {
            assert.strictEqual(stages[index], row.stage);
        } else {
            assert(!Object.hasOwn(row, "stage"));
        }
        assert.strictEqual(applied && index !== 0, Object.hasOwn(row, "stage_backfilled_by_108"));
    });
    assert(!Object.hasOwn(sources.findOne({source_id: "unrelated"}), "stage"));
    assert.strictEqual(applied ? 1 : 0, db.DATABASECHANGELOG.countDocuments({id: "108-revolution-source-stages"}));
}

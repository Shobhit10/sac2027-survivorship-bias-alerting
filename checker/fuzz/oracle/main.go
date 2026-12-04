// Oracle for the Paper S differential fuzzer.
//
// Reads a JSONL batch of cases on stdin (or -in FILE) and writes one JSONL result per case on stdout
// (or -out FILE). Each case is evaluated with the Prometheus v3.15.0 PromQL engine
// (github.com/prometheus/prometheus v0.315.0, revision 5241a27) over an in-memory sample store, in two
// worlds: "control" (no loss) and "loss" (the loss event of FORMAL_MODEL §1.2 applied to the chosen targets).
//
// Scrape-loop emulation (see ../README.md, "Oracle"):
//   - every series is scraped at a fixed interval aligned to 0 (as promtool does);
//   - discovery removal: a staleness marker at the first missed scrape (the first scheduled scrape >= at),
//     no samples after; the same for up/scrape_* series;
//   - scrape failure: the same for scrape-produced series; scraper-synthetic `up` and
//     `scrape_samples_*`/`scrape_series_added` keep reporting with value 0; `scrape_duration_seconds` keeps
//     its value;
//   - ingestion gap: samples stop, no marker.
//
// Recording rules are evaluated in order, at the evaluation interval, before the queried expressions (the
// same-group sequential semantics of the rule manager); a series that disappears from a recording rule's
// output gets a staleness marker at that evaluation, as rules/group.go does.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"runtime"
	"sort"
	"sync"
	"time"

	"github.com/prometheus/prometheus/model/histogram"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/model/value"
	"github.com/prometheus/prometheus/promql"
	"github.com/prometheus/prometheus/storage"
	"github.com/prometheus/prometheus/tsdb/chunkenc"
	"github.com/prometheus/prometheus/tsdb/chunks"
	"github.com/prometheus/prometheus/util/annotations"
)

// ------------------------------------------------------------------------------------------ input ---

type Piece struct {
	At    int64   `json:"at_ms"`
	V0    float64 `json:"v0"`
	Slope float64 `json:"slope"`
}

type SeriesSpec struct {
	Labels    map[string]string `json:"labels"`
	Target    string            `json:"target"`
	Synthetic string            `json:"synthetic"` // "", "up", "zero", "duration"
	Start     int64             `json:"start_ms"`
	Stop      *int64            `json:"stop_ms"`
	Interval  int64             `json:"interval_ms"`
	V0        float64           `json:"v0"`
	Slope     float64           `json:"slope"`  // per second
	Pieces    []Piece           `json:"pieces"` // optional piecewise-linear overrides from at_ms on
	Samples   [][2]any          `json:"samples"` // explicit [t_ms, value|"stale"]; overrides the generator
}

type RecSpec struct {
	Record string            `json:"record"`
	Expr   string            `json:"expr"`
	Labels map[string]string `json:"labels"`
}

type Loss struct {
	Targets []string `json:"targets"`
	Event   string   `json:"event"` // removal | scrape_failure | gap
	At      int64    `json:"at_ms"`
}

type Case struct {
	ID         string       `json:"id"`
	ScrapeMs   int64        `json:"scrape_ms"`
	EvalMs     int64        `json:"eval_ms"`
	StartMs    int64        `json:"start_ms"`
	EndMs      int64        `json:"end_ms"`
	QStartMs   *int64       `json:"q_start_ms"`
	QEndMs     *int64       `json:"q_end_ms"`
	Series     []SeriesSpec `json:"series"`
	LossSeries []SeriesSpec `json:"loss_series"` // explicit loss world (validation); else Loss is applied
	Rec        []RecSpec    `json:"rec"`
	Exprs      []string     `json:"exprs"`
	Sub        []string     `json:"sub"`
	Loss       *Loss        `json:"loss"`
	Worlds     []string     `json:"worlds"`
}

// ----------------------------------------------------------------------------------------- output ---

type OutSeries struct {
	Labels map[string]string `json:"l"`
	Steps  []int             `json:"s"`
	Values []any             `json:"v"`
}

type ExprRes struct {
	Err    string      `json:"err,omitempty"`
	Series []OutSeries `json:"r"`
}

type SubFlags struct {
	Err  string `json:"err,omitempty"`
	Neg  int    `json:"neg"`
	Inf  int    `json:"inf"`
	NaN  int    `json:"nan"`
	NaNs []int  `json:"nan_steps,omitempty"`
}

type WorldRes struct {
	RecErr string     `json:"rec_err,omitempty"`
	Exprs  []ExprRes  `json:"exprs"`
	Sub    []SubFlags `json:"sub,omitempty"`
}

type Result struct {
	ID     string              `json:"id"`
	Err    string              `json:"err,omitempty"`
	Worlds map[string]WorldRes `json:"worlds"`
	Ms     float64             `json:"ms"`
}

// --------------------------------------------------------------------------------- memory storage ---

type fSample struct {
	t int64
	f float64
}

func (s fSample) T() int64                        { return s.t }
func (s fSample) ST() int64                       { return 0 }
func (s fSample) F() float64                      { return s.f }
func (s fSample) H() *histogram.Histogram         { return nil }
func (s fSample) FH() *histogram.FloatHistogram   { return nil }
func (s fSample) Type() chunkenc.ValueType        { return chunkenc.ValFloat }
func (s fSample) Copy() chunks.Sample             { return s }

type memSeries struct {
	lset    labels.Labels
	samples []chunks.Sample
}

type memStore struct {
	series []*memSeries
}

func (m *memStore) add(lset labels.Labels, samples []chunks.Sample) {
	m.series = append(m.series, &memSeries{lset: lset, samples: samples})
}

func (m *memStore) sortSeries() {
	sort.Slice(m.series, func(i, j int) bool { return labels.Compare(m.series[i].lset, m.series[j].lset) < 0 })
}

func (m *memStore) Querier(_, _ int64) (storage.Querier, error) { return &memQuerier{m: m}, nil }

type memQuerier struct{ m *memStore }

func (q *memQuerier) Select(_ context.Context, _ bool, _ *storage.SelectHints, ms ...*labels.Matcher) storage.SeriesSet {
	var out []storage.Series
	for _, s := range q.m.series {
		ok := true
		for _, mt := range ms {
			if !mt.Matches(s.lset.Get(mt.Name)) {
				ok = false
				break
			}
		}
		if ok {
			out = append(out, storage.NewListSeries(s.lset, s.samples))
		}
	}
	return &sliceSeriesSet{series: out, i: -1}
}

func (q *memQuerier) LabelValues(context.Context, string, *storage.LabelHints, ...*labels.Matcher) ([]string, annotations.Annotations, error) {
	return nil, nil, nil
}

func (q *memQuerier) LabelNames(context.Context, *storage.LabelHints, ...*labels.Matcher) ([]string, annotations.Annotations, error) {
	return nil, nil, nil
}

func (q *memQuerier) Close() error { return nil }

type sliceSeriesSet struct {
	series []storage.Series
	i      int
}

func (s *sliceSeriesSet) Next() bool                        { s.i++; return s.i < len(s.series) }
func (s *sliceSeriesSet) At() storage.Series                { return s.series[s.i] }
func (s *sliceSeriesSet) Err() error                        { return nil }
func (s *sliceSeriesSet) Warnings() annotations.Annotations { return nil }

// ---------------------------------------------------------------------------------------- samples ---

var staleNaN = math.Float64frombits(value.StaleNaN)

func parseVal(x any) (float64, error) {
	switch v := x.(type) {
	case float64:
		return v, nil
	case string:
		switch v {
		case "stale":
			return staleNaN, nil
		case "NaN":
			return math.NaN(), nil
		case "+Inf", "Inf":
			return math.Inf(1), nil
		case "-Inf":
			return math.Inf(-1), nil
		}
	}
	return 0, fmt.Errorf("bad sample value %v", x)
}

// samplesFor builds the samples of one series in one world. loss is nil for the control world.
func samplesFor(c *Case, s *SeriesSpec, loss *Loss) ([]chunks.Sample, error) {
	if s.Samples != nil {
		out := make([]chunks.Sample, 0, len(s.Samples))
		for _, p := range s.Samples {
			tf, ok := p[0].(float64)
			if !ok {
				return nil, fmt.Errorf("bad sample time %v", p[0])
			}
			v, err := parseVal(p[1])
			if err != nil {
				return nil, err
			}
			out = append(out, fSample{t: int64(tf), f: v})
		}
		return out, nil
	}
	iv := s.Interval
	if iv <= 0 {
		iv = c.ScrapeMs
	}
	stop := c.EndMs
	if s.Stop != nil {
		stop = *s.Stop
	}
	lost := false
	if loss != nil {
		for _, tg := range loss.Targets {
			if tg == s.Target {
				lost = true
				break
			}
		}
	}
	out := make([]chunks.Sample, 0, (stop-s.Start)/iv+2)
	// Values are produced by repeated addition, exactly as promtool's series notation "a+bxn" expands
	// (promql/parser ParseSeriesDesc), so oracle and promtool data are bit-identical.
	pieceIdx := -1
	acc, inc := s.V0, s.Slope*(float64(iv)/1000.0)
	for t := s.Start; t <= stop; t += iv {
		for pieceIdx+1 < len(s.Pieces) && t >= s.Pieces[pieceIdx+1].At {
			pieceIdx++
			acc, inc = s.Pieces[pieceIdx].V0, s.Pieces[pieceIdx].Slope*(float64(iv)/1000.0)
		}
		cur := acc
		acc += inc
		if lost && t >= loss.At {
			switch loss.Event {
			case "gap":
				return out, nil
			case "scrape_failure":
				switch s.Synthetic {
				case "up", "zero":
					out = append(out, fSample{t: t, f: 0})
					continue
				case "duration":
					out = append(out, fSample{t: t, f: cur})
					continue
				}
				out = append(out, fSample{t: t, f: staleNaN})
				return out, nil
			case "removal":
				out = append(out, fSample{t: t, f: staleNaN})
				return out, nil
			default:
				return nil, fmt.Errorf("unknown loss event %q", loss.Event)
			}
		}
		out = append(out, fSample{t: t, f: cur})
	}
	return out, nil
}

// ----------------------------------------------------------------------------------------- engine ---

var engine *promql.Engine

func newEngine() *promql.Engine {
	return promql.NewEngine(promql.EngineOpts{
		MaxSamples:               50000000,
		Timeout:                  60 * time.Second,
		NoStepSubqueryIntervalFn: func(int64) int64 { return 60000 },
		EnableAtModifier:         true,
		EnableNegativeOffset:     true,
		EnableDelayedNameRemoval: false, // promtool default (feature flag off)
	})
}

func msTime(ms int64) time.Time { return time.Unix(0, 0).UTC().Add(time.Duration(ms) * time.Millisecond) }

type rSeries struct {
	Metric labels.Labels
	T      []int64
	F      []float64
	Hist   bool
}

// rangeQuery evaluates expr and copies the result before the query is closed: Close returns the point slices
// to the engine's pools, where concurrent queries would overwrite them.
func rangeQuery(st storage.Queryable, expr string, start, end, step int64) ([]rSeries, error) {
	q, err := engine.NewRangeQuery(context.Background(), st, nil, expr, msTime(start), msTime(end), time.Duration(step)*time.Millisecond)
	if err != nil {
		return nil, err
	}
	defer q.Close()
	res := q.Exec(context.Background())
	if res.Err != nil {
		return nil, res.Err
	}
	m, ok := res.Value.(promql.Matrix)
	if !ok {
		return nil, fmt.Errorf("unexpected result type %T", res.Value)
	}
	out := make([]rSeries, 0, len(m))
	for _, s := range m {
		rs := rSeries{Metric: s.Metric.Copy(), T: make([]int64, len(s.Floats)), F: make([]float64, len(s.Floats)),
			Hist: len(s.Histograms) > 0}
		for i, p := range s.Floats {
			rs.T[i], rs.F[i] = p.T, p.F
		}
		out = append(out, rs)
	}
	return out, nil
}

func encVal(f float64) any {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "+Inf"
	case math.IsInf(f, -1):
		return "-Inf"
	}
	return f
}

func labelMap(l labels.Labels) map[string]string {
	m := make(map[string]string, l.Len())
	l.Range(func(lb labels.Label) { m[lb.Name] = lb.Value })
	return m
}

// evalRec evaluates the recording rules in order and adds their series to the store.
func evalRec(c *Case, st *memStore) error {
	for _, r := range c.Rec {
		m, err := rangeQuery(st, r.Expr, c.StartMs, c.EndMs, c.EvalMs)
		if err != nil {
			return fmt.Errorf("recording rule %s: %w", r.Record, err)
		}
		nsteps := int((c.EndMs-c.StartMs)/c.EvalMs) + 1
		type acc struct {
			lset    labels.Labels
			present []bool
			vals    []float64
		}
		byKey := map[string]*acc{}
		var order []string
		for _, s := range m {
			b := labels.NewBuilder(s.Metric)
			b.Set(labels.MetricName, r.Record)
			for k, v := range r.Labels {
				if v == "" {
					b.Del(k)
				} else {
					b.Set(k, v)
				}
			}
			ls := b.Labels()
			key := ls.String()
			a, ok := byKey[key]
			if !ok {
				a = &acc{lset: ls, present: make([]bool, nsteps), vals: make([]float64, nsteps)}
				byKey[key] = a
				order = append(order, key)
			}
			for i := range s.T {
				k := int((s.T[i] - c.StartMs) / c.EvalMs)
				if a.present[k] {
					return fmt.Errorf("recording rule %s: vector contains metrics with the same labelset after applying rule labels", r.Record)
				}
				a.present[k] = true
				a.vals[k] = s.F[i]
			}
			if s.Hist {
				return fmt.Errorf("recording rule %s: native histograms not supported by the oracle", r.Record)
			}
		}
		for _, key := range order {
			a := byKey[key]
			var smp []chunks.Sample
			for k := 0; k < nsteps; k++ {
				t := c.StartMs + int64(k)*c.EvalMs
				if a.present[k] {
					smp = append(smp, fSample{t: t, f: a.vals[k]})
				} else if k > 0 && a.present[k-1] {
					smp = append(smp, fSample{t: t, f: staleNaN})
				}
			}
			st.add(a.lset, smp)
		}
		st.sortSeries()
	}
	return nil
}

func buildWorld(c *Case, world string) (*memStore, error) {
	st := &memStore{}
	specs := c.Series
	var loss *Loss
	if world == "loss" {
		if c.LossSeries != nil {
			specs = c.LossSeries
		} else {
			loss = c.Loss
		}
	}
	for i := range specs {
		s := &specs[i]
		smp, err := samplesFor(c, s, loss)
		if err != nil {
			return nil, err
		}
		st.add(labels.FromMap(s.Labels), smp)
	}
	st.sortSeries()
	return st, nil
}

func evalCase(c *Case) (res Result) {
	t0 := time.Now()
	res.ID = c.ID
	res.Worlds = map[string]WorldRes{}
	defer func() {
		if r := recover(); r != nil {
			if os.Getenv("ORACLE_PANIC") != "" {
				panic(r)
			}
			res.Err = fmt.Sprintf("panic: %v", r)
		}
		res.Ms = float64(time.Since(t0).Microseconds()) / 1000.0
	}()
	if c.EvalMs <= 0 || c.ScrapeMs <= 0 || c.EndMs <= c.StartMs {
		res.Err = "bad timing"
		return
	}
	worlds := c.Worlds
	if len(worlds) == 0 {
		worlds = []string{"control", "loss"}
	}
	qs, qe := c.StartMs, c.EndMs
	if c.QStartMs != nil {
		qs = *c.QStartMs
	}
	if c.QEndMs != nil {
		qe = *c.QEndMs
	}
	for _, w := range worlds {
		if w == "loss" && c.Loss == nil && c.LossSeries == nil {
			res.Err = "loss world requested without a loss"
			return
		}
		st, err := buildWorld(c, w)
		if err != nil {
			res.Err = err.Error()
			return
		}
		wr := WorldRes{}
		if err := evalRec(c, st); err != nil {
			wr.RecErr = err.Error()
			res.Worlds[w] = wr
			continue
		}
		for _, e := range c.Exprs {
			m, err := rangeQuery(st, e, qs, qe, c.EvalMs)
			er := ExprRes{Series: []OutSeries{}}
			if err != nil {
				er.Err = err.Error()
			} else {
				for _, s := range m {
					os := OutSeries{Labels: labelMap(s.Metric)}
					for i := range s.T {
						os.Steps = append(os.Steps, int((s.T[i]-qs)/c.EvalMs))
						os.Values = append(os.Values, encVal(s.F[i]))
					}
					if s.Hist {
						er.Err = "native histogram output"
					}
					er.Series = append(er.Series, os)
				}
			}
			wr.Exprs = append(wr.Exprs, er)
		}
		for _, e := range c.Sub {
			m, err := rangeQuery(st, e, c.StartMs, c.EndMs, c.EvalMs)
			sf := SubFlags{}
			if err != nil {
				sf.Err = err.Error()
			} else {
				nanSteps := map[int]bool{}
				for _, s := range m {
					for i := range s.T {
						switch {
						case math.IsNaN(s.F[i]):
							sf.NaN++
							nanSteps[int((s.T[i]-c.StartMs)/c.EvalMs)] = true
						case math.IsInf(s.F[i], 0):
							sf.Inf++
						case s.F[i] < 0:
							sf.Neg++
						}
					}
				}
				for k := range nanSteps {
					sf.NaNs = append(sf.NaNs, k)
				}
				sort.Ints(sf.NaNs)
			}
			wr.Sub = append(wr.Sub, sf)
		}
		res.Worlds[w] = wr
	}
	return
}

// ------------------------------------------------------------------------------------------- main ---

func main() {
	in := flag.String("in", "", "input JSONL (default stdin)")
	out := flag.String("out", "", "output JSONL (default stdout)")
	workers := flag.Int("workers", runtime.NumCPU(), "parallel workers")
	version := flag.Bool("version", false, "print the engine module version and exit")
	flag.Parse()
	if *version {
		fmt.Println("github.com/prometheus/prometheus v0.315.0 (Prometheus v3.15.0, rev 5241a27)")
		return
	}
	engine = newEngine()

	var r io.Reader = os.Stdin
	if *in != "" {
		f, err := os.Open(*in)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}
		defer f.Close()
		r = f
	}
	var w io.Writer = os.Stdout
	if *out != "" {
		f, err := os.Create(*out)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}
		defer f.Close()
		w = f
	}
	bw := bufio.NewWriterSize(w, 1<<20)
	defer bw.Flush()

	type job struct {
		idx  int
		line []byte
	}
	jobs := make(chan job, 1024)
	results := make(chan struct {
		idx int
		b   []byte
	}, 1024)
	var wg sync.WaitGroup
	for i := 0; i < *workers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := range jobs {
				var c Case
				var res Result
				if err := json.Unmarshal(j.line, &c); err != nil {
					res = Result{Err: "json: " + err.Error()}
				} else {
					res = evalCase(&c)
				}
				b, err := json.Marshal(res)
				if err != nil {
					b, _ = json.Marshal(Result{ID: c.ID, Err: "encode: " + err.Error()})
				}
				results <- struct {
					idx int
					b   []byte
				}{j.idx, b}
			}
		}()
	}
	// Writer keeps input order.
	done := make(chan struct{})
	go func() {
		pending := map[int][]byte{}
		next := 0
		for r := range results {
			pending[r.idx] = r.b
			for {
				b, ok := pending[next]
				if !ok {
					break
				}
				bw.Write(b)
				bw.WriteByte('\n')
				delete(pending, next)
				next++
			}
		}
		close(done)
	}()
	sc := bufio.NewScanner(r)
	sc.Buffer(make([]byte, 1<<20), 1<<28)
	idx := 0
	for sc.Scan() {
		line := append([]byte(nil), sc.Bytes()...)
		if len(line) == 0 {
			continue
		}
		jobs <- job{idx: idx, line: line}
		idx++
	}
	if err := sc.Err(); err != nil && !errors.Is(err, io.EOF) {
		fmt.Fprintln(os.Stderr, "read:", err)
	}
	close(jobs)
	wg.Wait()
	close(results)
	<-done
}

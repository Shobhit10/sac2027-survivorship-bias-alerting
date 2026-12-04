// selx: selector/structure extractor for PromQL expressions (E3 harness).
//
// Reads JSON lines {"id": ..., "expr": "..."} on stdin and writes one JSON line per input
// on stdout, using the official Prometheus PromQL parser
// (github.com/prometheus/prometheus/promql/parser, the module release of promtool 3.15.0).
// Parser options are the defaults of `promtool test rules` without --enable-feature
// (experimental functions, duration expressions, extended range selectors and binop fill
// modifiers all disabled), so an expression that selx cannot parse is one promtool rejects.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"time"

	"github.com/prometheus/prometheus/promql/parser"
)

type input struct {
	ID   any    `json:"id"`
	Expr string `json:"expr"`
}

type matcher struct {
	Name  string `json:"name"`
	Type  string `json:"type"`
	Value string `json:"value"`
}

type subquery struct {
	RangeS  float64 `json:"range_s"`
	OffsetS float64 `json:"offset_s"`
	StepS   float64 `json:"step_s"`
	At      bool    `json:"at"`
}

type selector struct {
	Name       string     `json:"name"`
	Matchers   []matcher  `json:"matchers"`
	RangeS     *float64   `json:"range_s"` // set when the selector is a matrix selector
	OffsetS    float64    `json:"offset_s"`
	At         bool       `json:"at"`
	Subqueries []subquery `json:"subqueries"` // enclosing subqueries, outermost first
	LookbackS  float64    `json:"lookback_s"` // own range+offset plus enclosing subquery range+offset
	Func       string     `json:"func"`       // innermost enclosing function call ("" if none)
	Calls      []string   `json:"calls"`      // all enclosing function calls, outermost first
	Aggs       []string   `json:"aggs"`       // enclosing aggregation operators, outermost first
	Text       string     `json:"text"`       // source text of the selector
}

type aggregation struct {
	Op       string   `json:"op"`
	Grouping []string `json:"grouping"`
	Without  bool     `json:"without"`
	Param    any      `json:"param"`
}

type binop struct {
	Op             string   `json:"op"`
	ReturnBool     bool     `json:"bool"`
	VectorMatching bool     `json:"vector_matching"`
	Card           string   `json:"card,omitempty"`
	On             bool     `json:"on"`
	Matching       []string `json:"matching"`
	Include        []string `json:"include"`
}

type output struct {
	ID             any           `json:"id"`
	OK             bool          `json:"ok"`
	Error          string        `json:"error,omitempty"`
	Canonical      string        `json:"canonical,omitempty"`
	Selectors      []selector    `json:"selectors"`
	Aggregations   []aggregation `json:"aggregations"`
	Binops         []binop       `json:"binops"`
	Functions      []string      `json:"functions"`
	Numbers        []float64     `json:"numbers"`         // finite numeric literals, durations excluded
	SpecialNumbers []string      `json:"special_numbers"` // non-finite literals (Inf, NaN)
	DurationNums   []float64     `json:"duration_numbers"`
	Strings        []string      `json:"strings"`
	MaxRangeS      float64       `json:"max_range_s"`
	MaxOffsetS     float64       `json:"max_offset_s"`
	MaxLookbackS   float64       `json:"max_lookback_s"` // max over selectors of range+offset (incl. subqueries)
	HasSubquery    bool          `json:"has_subquery"`
	HasAt          bool          `json:"has_at"`
	ParserVersion  string        `json:"parser_module"`
}

// parserModule is the module version this binary is built against (see go.mod).
const parserModule = "github.com/prometheus/prometheus v0.315.0"

func secs(d time.Duration) float64 { return d.Seconds() }

func analyse(id any, src string) output {
	out := output{ID: id, ParserVersion: parserModule,
		Selectors: []selector{}, Aggregations: []aggregation{}, Binops: []binop{},
		Functions: []string{}, Numbers: []float64{}, SpecialNumbers: []string{},
		DurationNums: []float64{}, Strings: []string{}}
	p := parser.NewParser(parser.Options{})
	expr, err := p.ParseExpr(src)
	if err != nil {
		out.Error = err.Error()
		return out
	}
	out.OK = true
	out.Canonical = expr.String()

	parser.Inspect(expr, func(node parser.Node, path []parser.Node) error {
		switch n := node.(type) {
		case *parser.VectorSelector:
			s := selector{Name: n.Name, Matchers: []matcher{}, Subqueries: []subquery{},
				Calls: []string{}, Aggs: []string{}}
			for _, m := range n.LabelMatchers {
				if m.Name == "__name__" && m.Type.String() == "=" && m.Value == n.Name {
					continue // the implicit name matcher
				}
				s.Matchers = append(s.Matchers, matcher{Name: m.Name, Type: m.Type.String(), Value: m.Value})
			}
			s.OffsetS = secs(n.OriginalOffset)
			s.At = n.Timestamp != nil || n.StartOrEnd != 0
			look := s.OffsetS
			if len(path) > 0 {
				if ms, ok := path[len(path)-1].(*parser.MatrixSelector); ok {
					r := secs(ms.Range)
					s.RangeS = &r
					look += r
					out.MaxRangeS = math.Max(out.MaxRangeS, r)
					pr := ms.PositionRange()
					if int(pr.End) <= len(src) && pr.Start >= 0 && pr.Start <= pr.End {
						s.Text = src[pr.Start:pr.End]
					}
				}
			}
			if s.Text == "" {
				pr := n.PositionRange()
				if int(pr.End) <= len(src) && pr.Start >= 0 && pr.Start <= pr.End {
					s.Text = src[pr.Start:pr.End]
				}
			}
			out.MaxOffsetS = math.Max(out.MaxOffsetS, s.OffsetS)
			for _, a := range path {
				switch pa := a.(type) {
				case *parser.SubqueryExpr:
					sq := subquery{RangeS: secs(pa.Range), OffsetS: secs(pa.OriginalOffset),
						StepS: secs(pa.Step), At: pa.Timestamp != nil || pa.StartOrEnd != 0}
					s.Subqueries = append(s.Subqueries, sq)
					look += sq.RangeS + sq.OffsetS
				case *parser.Call:
					s.Calls = append(s.Calls, pa.Func.Name)
				case *parser.AggregateExpr:
					s.Aggs = append(s.Aggs, pa.Op.String())
				}
			}
			if len(s.Calls) > 0 {
				s.Func = s.Calls[len(s.Calls)-1]
			}
			s.LookbackS = look
			out.MaxLookbackS = math.Max(out.MaxLookbackS, look)
			if s.At {
				out.HasAt = true
			}
			out.Selectors = append(out.Selectors, s)
		case *parser.SubqueryExpr:
			out.HasSubquery = true
			out.MaxRangeS = math.Max(out.MaxRangeS, secs(n.Range))
			out.MaxOffsetS = math.Max(out.MaxOffsetS, secs(n.OriginalOffset))
			if n.Timestamp != nil || n.StartOrEnd != 0 {
				out.HasAt = true
			}
		case *parser.AggregateExpr:
			a := aggregation{Op: n.Op.String(), Grouping: []string{}, Without: n.Without}
			a.Grouping = append(a.Grouping, n.Grouping...)
			switch pv := n.Param.(type) {
			case *parser.NumberLiteral:
				a.Param = pv.Val
			case *parser.StringLiteral:
				a.Param = pv.Val
			case nil:
			default:
				a.Param = pv.String()
			}
			out.Aggregations = append(out.Aggregations, a)
		case *parser.BinaryExpr:
			b := binop{Op: n.Op.String(), ReturnBool: n.ReturnBool, Matching: []string{}, Include: []string{}}
			if vm := n.VectorMatching; vm != nil {
				b.VectorMatching = true
				b.Card = vm.Card.String()
				b.On = vm.On
				b.Matching = append(b.Matching, vm.MatchingLabels...)
				b.Include = append(b.Include, vm.Include...)
			}
			out.Binops = append(out.Binops, b)
		case *parser.Call:
			out.Functions = append(out.Functions, n.Func.Name)
		case *parser.NumberLiteral:
			switch {
			case n.Duration:
				out.DurationNums = append(out.DurationNums, n.Val)
			case math.IsInf(n.Val, 0) || math.IsNaN(n.Val):
				out.SpecialNumbers = append(out.SpecialNumbers, fmt.Sprint(n.Val))
			default:
				out.Numbers = append(out.Numbers, n.Val)
			}
		case *parser.StringLiteral:
			out.Strings = append(out.Strings, n.Val)
		}
		return nil
	})
	return out
}

func main() {
	if len(os.Args) > 1 && (os.Args[1] == "-version" || os.Args[1] == "--version") {
		fmt.Println("selx", parserModule)
		return
	}
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 1024*1024), 64*1024*1024)
	w := bufio.NewWriter(os.Stdout)
	defer w.Flush()
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	for in.Scan() {
		line := in.Bytes()
		if len(line) == 0 {
			continue
		}
		var rec input
		if err := json.Unmarshal(line, &rec); err != nil {
			_ = enc.Encode(output{OK: false, Error: "bad input line: " + err.Error(), ParserVersion: parserModule})
			continue
		}
		if err := enc.Encode(analyse(rec.ID, rec.Expr)); err != nil {
			fmt.Fprintln(os.Stderr, "encode:", err)
			os.Exit(2)
		}
	}
	if err := in.Err(); err != nil {
		fmt.Fprintln(os.Stderr, "read:", err)
		os.Exit(2)
	}
}

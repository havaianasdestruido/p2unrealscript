//=============================================================================
// P2EMathLUT.
//=============================================================================
// Fast math approximations backed by lookup tables whose constants are
// embedded directly in this source file. Not a new runtime: plain UnrealScript,
// compiled into Postal2Extras like any other class.
//
// SIN TABLE
//   Replaces   : Sin() (native(187), Core.Object) and, indirectly, Cos() via a
//                quarter-period phase shift. Native calls stay available; use
//                this only where a script-side evaluation is desirable (e.g.
//                per-tick interpolation code) and 7.6e-5 max abs error is
//                acceptable (never for aiming, ballistics or gameplay logic
//                with strict correctness needs).
//   Domain     : radians, wrapped to [0, 2*Pi) via the native % operator.
//   Entries    : SinTable[i] = sin(i * 2*Pi / 256), i in [0, 255].
//   Indexing   : Phase = wrapped_radians * (256 / 2*Pi); idx = int(Phase);
//                linear interpolation between SinTable[idx & 255] and
//                SinTable[(idx + 1) & 255].
//   Error      : linear interpolation bound h^2/8 = 7.54e-5 max abs error,
//                measured at 7.53e-5 across 2,000,000 dense samples plus
//                edge inputs (tools/lut/generate_luts.py verify). All error
//                is absolute; near multiples of Pi relative error grows as
//                |sin(x)| -> 0 (expected, documented).
//   Memory     : 1 KiB of float constants (256 x 4 bytes).
//   Generation : tools/lut/generate_luts.py (deterministic, stdlib-only);
//                the `verify` subcommand parses this file and re-checks
//                every constant against libm.
//   Wrap       : inputs outside [0, 2*Pi) are wrapped by the native %
//                operator before table indexing (sign follows the dividend,
//                so a negative remainder is offset by +256 phases afterwards).
//                Like the native Sin(), range reduction of huge magnitudes
//                (|x| >~ 1e7) loses float precision; call sites here never
//                approach that. NaN inputs propagate NaN, as with Sin().
//
// Do NOT add or hand-edit SinTable entries. Regenerate with:
//   python3 tools/lut/generate_luts.py generate > /tmp/table.inc
// and update this file, or simply re-run the documented update procedure in
// docs/optimization/LUT.md. Verify with:
//   python3 tools/lut/generate_luts.py verify
//=============================================================================
class P2EMathLUT extends Object
    abstract;

const TABLE_SIZE = 256;                 // number of embedded sine entries (power of two)
const TABLE_SIZE_MINUS_ONE = 255;       // TABLE_SIZE - 1, mask for wraparound
const TABLE_PHASE_PER_RADIAN = 40.7436654315252; // 256 / (2*Pi)
const TWO_PI = 6.283185307179586;
const HALF_PI = 1.5707963267949;

// SinTable[i] = sin(i * 2*Pi / 256). Embedded, precomputed, deterministic.
// Treat as read-only; initialized in defaultproperties from the generator
// output. See the header comment and docs/optimization/LUT.md before changing.
// (Not declared `const`: this mirrors the exact var+defaultproperties pattern
// already proven in this codebase for script float fixed-arrays; `const` on
// script fixed arrays is not exercised anywhere in the sources and the engine
// toolchain is unavailable to verify it here.)
var float SinTable[256];

///////////////////////////////////////////////////////////////////////////////
// Internal: sample the sine table at Phase in [0, 256) with linear
// interpolation. Phase wraps at 256 via the power-of-two mask.
///////////////////////////////////////////////////////////////////////////////
static final function float SampleSine(float Phase)
{
    local int i0, i1;
    local float frac;

    i0 = int(Phase);
    frac = Phase - float(i0);
    i1 = (i0 + 1) & TABLE_SIZE_MINUS_ONE;
    i0 = i0 & TABLE_SIZE_MINUS_ONE;

    return default.SinTable[i0] + frac * (default.SinTable[i1] - default.SinTable[i0]);
}

///////////////////////////////////////////////////////////////////////////////
// Approximate sin(Radians). Max abs error ~= 7.6e-5 across the full domain.
// For exact evaluation use the native Sin() instead.
///////////////////////////////////////////////////////////////////////////////
static final function float FastSin(float Radians)
{
    local float Phase;

    // native(173) float % float wraps the domain; sign follows the dividend,
    // so push negative remainders back into [0, 256).
    Phase = (Radians % TWO_PI) * TABLE_PHASE_PER_RADIAN;
    if (Phase < 0.0)
        Phase += TABLE_SIZE;

    return SampleSine(Phase);
}

///////////////////////////////////////////////////////////////////////////////
// Approximate cos(Radians) = FastSin(Radians + Pi/2). Same error bound.
///////////////////////////////////////////////////////////////////////////////
static final function float FastCos(float Radians)
{
    return FastSin(Radians + HALF_PI);
}

///////////////////////////////////////////////////////////////////////////////
// Development aid / self-check: largest absolute error of FastSin/FastCos
// against the native Sin/Cos over a dense sampling of [0, 2*Pi).
// Not called at runtime. Returns ~7.6e-5.
///////////////////////////////////////////////////////////////////////////////
static final function float SelfTestMaxAbsError()
{
    local int i;
    local float err, worst, r;

    worst = 0.0;
    for (i = 0; i <= 720; i++)
    {
        r = (float(i) / 720.0) * TWO_PI;
        err = Abs(FastSin(r) - Sin(r));
        if (err > worst)
            worst = err;
        err = Abs(FastCos(r) - Cos(r));
        if (err > worst)
            worst = err;
    }
    return worst;
}

defaultproperties
{
	SinTable(0)=0.0000000000
	SinTable(1)=0.0245412285
	SinTable(2)=0.0490676743
	SinTable(3)=0.0735645636
	SinTable(4)=0.0980171403
	SinTable(5)=0.1224106752
	SinTable(6)=0.1467304745
	SinTable(7)=0.1709618888
	SinTable(8)=0.1950903220
	SinTable(9)=0.2191012402
	SinTable(10)=0.2429801799
	SinTable(11)=0.2667127575
	SinTable(12)=0.2902846773
	SinTable(13)=0.3136817404
	SinTable(14)=0.3368898534
	SinTable(15)=0.3598950365
	SinTable(16)=0.3826834324
	SinTable(17)=0.4052413140
	SinTable(18)=0.4275550934
	SinTable(19)=0.4496113297
	SinTable(20)=0.4713967368
	SinTable(21)=0.4928981922
	SinTable(22)=0.5141027442
	SinTable(23)=0.5349976199
	SinTable(24)=0.5555702330
	SinTable(25)=0.5758081914
	SinTable(26)=0.5956993045
	SinTable(27)=0.6152315906
	SinTable(28)=0.6343932842
	SinTable(29)=0.6531728430
	SinTable(30)=0.6715589548
	SinTable(31)=0.6895405447
	SinTable(32)=0.7071067812
	SinTable(33)=0.7242470830
	SinTable(34)=0.7409511254
	SinTable(35)=0.7572088465
	SinTable(36)=0.7730104534
	SinTable(37)=0.7883464276
	SinTable(38)=0.8032075315
	SinTable(39)=0.8175848132
	SinTable(40)=0.8314696123
	SinTable(41)=0.8448535652
	SinTable(42)=0.8577286100
	SinTable(43)=0.8700869911
	SinTable(44)=0.8819212643
	SinTable(45)=0.8932243012
	SinTable(46)=0.9039892931
	SinTable(47)=0.9142097557
	SinTable(48)=0.9238795325
	SinTable(49)=0.9329927988
	SinTable(50)=0.9415440652
	SinTable(51)=0.9495281806
	SinTable(52)=0.9569403357
	SinTable(53)=0.9637760658
	SinTable(54)=0.9700312532
	SinTable(55)=0.9757021300
	SinTable(56)=0.9807852804
	SinTable(57)=0.9852776424
	SinTable(58)=0.9891765100
	SinTable(59)=0.9924795346
	SinTable(60)=0.9951847267
	SinTable(61)=0.9972904567
	SinTable(62)=0.9987954562
	SinTable(63)=0.9996988187
	SinTable(64)=1.0000000000
	SinTable(65)=0.9996988187
	SinTable(66)=0.9987954562
	SinTable(67)=0.9972904567
	SinTable(68)=0.9951847267
	SinTable(69)=0.9924795346
	SinTable(70)=0.9891765100
	SinTable(71)=0.9852776424
	SinTable(72)=0.9807852804
	SinTable(73)=0.9757021300
	SinTable(74)=0.9700312532
	SinTable(75)=0.9637760658
	SinTable(76)=0.9569403357
	SinTable(77)=0.9495281806
	SinTable(78)=0.9415440652
	SinTable(79)=0.9329927988
	SinTable(80)=0.9238795325
	SinTable(81)=0.9142097557
	SinTable(82)=0.9039892931
	SinTable(83)=0.8932243012
	SinTable(84)=0.8819212643
	SinTable(85)=0.8700869911
	SinTable(86)=0.8577286100
	SinTable(87)=0.8448535652
	SinTable(88)=0.8314696123
	SinTable(89)=0.8175848132
	SinTable(90)=0.8032075315
	SinTable(91)=0.7883464276
	SinTable(92)=0.7730104534
	SinTable(93)=0.7572088465
	SinTable(94)=0.7409511254
	SinTable(95)=0.7242470830
	SinTable(96)=0.7071067812
	SinTable(97)=0.6895405447
	SinTable(98)=0.6715589548
	SinTable(99)=0.6531728430
	SinTable(100)=0.6343932842
	SinTable(101)=0.6152315906
	SinTable(102)=0.5956993045
	SinTable(103)=0.5758081914
	SinTable(104)=0.5555702330
	SinTable(105)=0.5349976199
	SinTable(106)=0.5141027442
	SinTable(107)=0.4928981922
	SinTable(108)=0.4713967368
	SinTable(109)=0.4496113297
	SinTable(110)=0.4275550934
	SinTable(111)=0.4052413140
	SinTable(112)=0.3826834324
	SinTable(113)=0.3598950365
	SinTable(114)=0.3368898534
	SinTable(115)=0.3136817404
	SinTable(116)=0.2902846773
	SinTable(117)=0.2667127575
	SinTable(118)=0.2429801799
	SinTable(119)=0.2191012402
	SinTable(120)=0.1950903220
	SinTable(121)=0.1709618888
	SinTable(122)=0.1467304745
	SinTable(123)=0.1224106752
	SinTable(124)=0.0980171403
	SinTable(125)=0.0735645636
	SinTable(126)=0.0490676743
	SinTable(127)=0.0245412285
	SinTable(128)=0.0000000000
	SinTable(129)=-0.0245412285
	SinTable(130)=-0.0490676743
	SinTable(131)=-0.0735645636
	SinTable(132)=-0.0980171403
	SinTable(133)=-0.1224106752
	SinTable(134)=-0.1467304745
	SinTable(135)=-0.1709618888
	SinTable(136)=-0.1950903220
	SinTable(137)=-0.2191012402
	SinTable(138)=-0.2429801799
	SinTable(139)=-0.2667127575
	SinTable(140)=-0.2902846773
	SinTable(141)=-0.3136817404
	SinTable(142)=-0.3368898534
	SinTable(143)=-0.3598950365
	SinTable(144)=-0.3826834324
	SinTable(145)=-0.4052413140
	SinTable(146)=-0.4275550934
	SinTable(147)=-0.4496113297
	SinTable(148)=-0.4713967368
	SinTable(149)=-0.4928981922
	SinTable(150)=-0.5141027442
	SinTable(151)=-0.5349976199
	SinTable(152)=-0.5555702330
	SinTable(153)=-0.5758081914
	SinTable(154)=-0.5956993045
	SinTable(155)=-0.6152315906
	SinTable(156)=-0.6343932842
	SinTable(157)=-0.6531728430
	SinTable(158)=-0.6715589548
	SinTable(159)=-0.6895405447
	SinTable(160)=-0.7071067812
	SinTable(161)=-0.7242470830
	SinTable(162)=-0.7409511254
	SinTable(163)=-0.7572088465
	SinTable(164)=-0.7730104534
	SinTable(165)=-0.7883464276
	SinTable(166)=-0.8032075315
	SinTable(167)=-0.8175848132
	SinTable(168)=-0.8314696123
	SinTable(169)=-0.8448535652
	SinTable(170)=-0.8577286100
	SinTable(171)=-0.8700869911
	SinTable(172)=-0.8819212643
	SinTable(173)=-0.8932243012
	SinTable(174)=-0.9039892931
	SinTable(175)=-0.9142097557
	SinTable(176)=-0.9238795325
	SinTable(177)=-0.9329927988
	SinTable(178)=-0.9415440652
	SinTable(179)=-0.9495281806
	SinTable(180)=-0.9569403357
	SinTable(181)=-0.9637760658
	SinTable(182)=-0.9700312532
	SinTable(183)=-0.9757021300
	SinTable(184)=-0.9807852804
	SinTable(185)=-0.9852776424
	SinTable(186)=-0.9891765100
	SinTable(187)=-0.9924795346
	SinTable(188)=-0.9951847267
	SinTable(189)=-0.9972904567
	SinTable(190)=-0.9987954562
	SinTable(191)=-0.9996988187
	SinTable(192)=-1.0000000000
	SinTable(193)=-0.9996988187
	SinTable(194)=-0.9987954562
	SinTable(195)=-0.9972904567
	SinTable(196)=-0.9951847267
	SinTable(197)=-0.9924795346
	SinTable(198)=-0.9891765100
	SinTable(199)=-0.9852776424
	SinTable(200)=-0.9807852804
	SinTable(201)=-0.9757021300
	SinTable(202)=-0.9700312532
	SinTable(203)=-0.9637760658
	SinTable(204)=-0.9569403357
	SinTable(205)=-0.9495281806
	SinTable(206)=-0.9415440652
	SinTable(207)=-0.9329927988
	SinTable(208)=-0.9238795325
	SinTable(209)=-0.9142097557
	SinTable(210)=-0.9039892931
	SinTable(211)=-0.8932243012
	SinTable(212)=-0.8819212643
	SinTable(213)=-0.8700869911
	SinTable(214)=-0.8577286100
	SinTable(215)=-0.8448535652
	SinTable(216)=-0.8314696123
	SinTable(217)=-0.8175848132
	SinTable(218)=-0.8032075315
	SinTable(219)=-0.7883464276
	SinTable(220)=-0.7730104534
	SinTable(221)=-0.7572088465
	SinTable(222)=-0.7409511254
	SinTable(223)=-0.7242470830
	SinTable(224)=-0.7071067812
	SinTable(225)=-0.6895405447
	SinTable(226)=-0.6715589548
	SinTable(227)=-0.6531728430
	SinTable(228)=-0.6343932842
	SinTable(229)=-0.6152315906
	SinTable(230)=-0.5956993045
	SinTable(231)=-0.5758081914
	SinTable(232)=-0.5555702330
	SinTable(233)=-0.5349976199
	SinTable(234)=-0.5141027442
	SinTable(235)=-0.4928981922
	SinTable(236)=-0.4713967368
	SinTable(237)=-0.4496113297
	SinTable(238)=-0.4275550934
	SinTable(239)=-0.4052413140
	SinTable(240)=-0.3826834324
	SinTable(241)=-0.3598950365
	SinTable(242)=-0.3368898534
	SinTable(243)=-0.3136817404
	SinTable(244)=-0.2902846773
	SinTable(245)=-0.2667127575
	SinTable(246)=-0.2429801799
	SinTable(247)=-0.2191012402
	SinTable(248)=-0.1950903220
	SinTable(249)=-0.1709618888
	SinTable(250)=-0.1467304745
	SinTable(251)=-0.1224106752
	SinTable(252)=-0.0980171403
	SinTable(253)=-0.0735645636
	SinTable(254)=-0.0490676743
	SinTable(255)=-0.0245412285
}

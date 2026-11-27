"""Translate a verified portable timeline into one connected FFmpeg graph."""
from pathlib import Path
import math

MICROS = 1_000_000


def sec(value):
    return f'{value / MICROS:.6f}'


def escape_path(value, work):
    path = Path(value).resolve()
    try:
        path = path.relative_to(Path(work).resolve())
    except ValueError:
        pass
    return path.as_posix().replace('\\', r'\\').replace(':', r'\:').replace("'", r"\'")


def color(value, fallback):
    value = value if isinstance(value, str) and len(value) == 7 and value.startswith('#') else fallback
    return '0x' + value[1:]


def atempo_chain(speed):
    speed = float(speed)
    parts = []
    while speed > 2:
        parts.append('atempo=2')
        speed /= 2
    while speed < .5:
        parts.append('atempo=0.5')
        speed /= .5
    parts.append(f'atempo={speed:.6f}')
    return ','.join(parts)


def material_index(timeline):
    result = {}
    for values in timeline.get('materials', {}).values():
        if isinstance(values, list):
            for value in values:
                if isinstance(value, dict) and value.get('id'):
                    result[value['id']] = value
    return result


def keyframe_expression(segment, channel, default, time='t'):
    points = segment.get('keyframes', {}).get(channel)
    if not points:
        return f'{float(default):.8f}'
    result = f'{float(points[-1]["value"]):.8f}'
    for left, right in reversed(list(zip(points, points[1:]))):
        start, end = left['at_us'] / MICROS, right['at_us'] / MICROS
        value = float(left['value'])
        slope = (float(right['value']) - value) / (end - start)
        result = (f'if(lt({time},{end:.8f}),{value:.8f}+({slope:.8f})*'
                  f'({time}-{start:.8f}),{result})')
    return result


def volume_filter(segment):
    points = segment.get('keyframes', {}).get('volume')
    if points:
        return f"volume='{keyframe_expression(segment, 'volume', segment.get('volume', 1))}':eval=frame"
    return f"volume={float(segment.get('volume', 1)):.6f}"


def text_pixels(material, width, height):
    factor = width / 172.8 if material.get('single_line') else height / 100
    return max(1 if material.get('single_line') else 12, round(float(material.get('font_size', 6)) * factor))


def _rotated_text_canvas(width, height, segment, material):
    font_size = text_pixels(material, width, height)
    scales = segment.get('keyframes', {}).get('scale', [])
    max_scale = max([1.0] + [float(point['value']) for point in scales])
    border = round(float(material.get('border_width', .05)) * font_size * max_scale)
    width_bound = font_size * max_scale * max(1, len(material['text'])) * 2 + 2 * border
    height_bound = font_size * max_scale * 2 + 2 * border
    text_extent = math.ceil(math.hypot(width_bound, height_bound)) + 8
    side = math.ceil(math.hypot(width, height)) + text_extent
    return max(2, side + side % 2)


def mask_alpha(mask):
    width = float(mask.get('width', .28))
    height = float(mask.get('height', 1 if mask.get('shape') == 'line' else .5))
    center_x = .5 + float(mask.get('x', 0)) / 2
    center_y = .5 - float(mask.get('y', 0)) / 2
    angle = float(mask.get('rotation', 0)) * 3.141592653589793 / 180
    dx = f'((X-{center_x:.8f}*W)*cos({angle:.8f})+(Y-{center_y:.8f}*H)*sin({angle:.8f}))'
    dy = f'(-(X-{center_x:.8f}*W)*sin({angle:.8f})+(Y-{center_y:.8f}*H)*cos({angle:.8f}))'
    rx, ry = f'({width:.8f}*W/2)', f'({height:.8f}*H/2)'
    feather = float(mask.get('feather', 0))
    round_corner = float(mask.get('round_corner', 0))
    shape = mask['shape']
    if shape == 'circle':
        distance = f'(hypot({dx}/{rx},{dy}/{ry})-1)*min({rx},{ry})'
    elif shape == 'rectangle':
        if round_corner:
            radius = f'(min({rx},{ry})*{round_corner:.8f})'
            qx, qy = f'(abs({dx})-{rx}+{radius})', f'(abs({dy})-{ry}+{radius})'
            distance = (f'(hypot(max({qx},0),max({qy},0))+'
                        f'min(max({qx},{qy}),0)-{radius})')
        else:
            distance = f'max(abs({dx})-{rx},abs({dy})-{ry})'
    elif shape == 'line':
        distance = f'-{dx}'
    elif shape == 'mirror':
        distance = f'abs({dx})-{rx}'
    elif shape == 'star':
        distance = (f'(hypot({dx}/{rx},{dy}/{ry})-'
                    f'(0.5+0.5*cos(5*atan2({dy}/{ry},{dx}/{rx}))))*min({rx},{ry})')
    elif shape == 'heart':
        x, y = f'({dx}/{rx})', f'({dy}/{ry})'
        distance = f'((({x})^2+({y})^2-1)^3-({x})^2*({y})^3)*min({rx},{ry})'
    else:
        raise ValueError('Unsupported mask shape: ' + str(shape))
    if feather:
        edge = f'(min({rx},{ry})*{feather:.8f})'
        alpha = f'clip(0.5-({distance})/{edge},0,1)'
        # Cubic smoothstep gives a softer ramp while keeping a finite feather band.
        alpha = f'(({alpha})^2*(3-2*({alpha})))'
    else:
        alpha = f'if(lte({distance},0),1,0)'
    if mask.get('invert', False):
        alpha = f'(1-({alpha}))'
    return f'({alpha})*255'


def shake_expression(effects, axis, width, height, max_range, total_range):
    scale = min(1, 1 / total_range) if total_range else 0
    terms = []
    for segment in effects:
        target = segment['target_timerange']
        start = int(target['start']) / MICROS
        end = (int(target['start']) + int(target['duration'])) / MICROS
        params = segment.get('params', {})
        amount = float(params.get('range', .15)) * scale
        frequency = .5 + float(params.get('speed', .33)) * 7.5
        wave = 'sin' if axis == 'x' else 'cos'
        dimension = width if axis == 'x' else height
        phase = 0 if axis == 'x' else .37
        value = (f'{wave}((t-{start:.6f})*{frequency:.6f}*2*PI+{phase})'
                 f'*{amount:.8f}*{dimension}*0.04')
        terms.append(f'if(between(t,{start:.6f},{end:.6f}),{value},0)')
    return '+'.join(terms) if terms else '0'


def build(timeline, work, font=None):
    """Return inputs, graph, final video/audio labels and warnings."""
    work = Path(work)
    canvas = timeline['canvas_config']
    width, height, fps = int(canvas['width']), int(canvas['height']), int(timeline['fps'])
    total = int(timeline['duration'])
    materials = material_index(timeline)
    inputs, filters, audio_parts, warnings = [], [], [], []

    def add_input(material):
        path = Path(material['path'])
        checked = path if path.is_absolute() else work / path
        if not checked.is_file() or checked.is_symlink():
            raise ValueError('Missing staged material: ' + str(path))
        inputs.append({'path': str(path), 'index': len(inputs),
                       'still': bool(material.get('still')) or
                       path.suffix.lower() in {'.png', '.jpg', '.jpeg'}})
        return len(inputs) - 1

    filters.append(f'color=c=black:s={width}x{height}:r={fps}:d={sec(total)}[vcanvas]')
    current_video = '[vcanvas]'
    video_tracks = [track for track in timeline.get('tracks', []) if track.get('type') == 'video']
    for ti, track in enumerate(video_tracks):
        for si, segment in enumerate(track.get('segments', [])):
            material = materials[segment['material_id']]
            index = add_input(material)
            source = segment['source_timerange']
            target = segment['target_timerange']
            start, duration = int(target['start']), int(target['duration'])
            speed = float(segment.get('speed', 1))
            incoming = 0
            if ti == 0 and si:
                transition = track['segments'][si - 1].get('transition_out')
                incoming = int(transition['duration_us']) // 2 if transition else 0
            outgoing = (int(segment.get('transition_out', {}).get('duration_us', 0)) // 2
                        if ti == 0 else 0)
            effective_start = start - incoming
            effective_duration = duration + incoming + outgoing
            requested_source_start = int(source['start']) - round(incoming * speed)
            requested_source_duration = int(source['duration']) + round((incoming + outgoing) * speed)
            source_end = int(material.get('duration_us', source['start'] + source['duration']))
            edge_start_source = max(0, -requested_source_start)
            edge_end_source = max(0, requested_source_start + requested_source_duration - source_end)
            edge_start = edge_start_source / speed
            edge_end = edge_end_source / speed
            source_start = max(0, requested_source_start)
            source_duration = max(1, requested_source_duration - edge_start_source - edge_end_source)
            raw = f'vr{ti}_{si}'
            placed = f'vp{ti}_{si}'
            chain = (f'[{index}:v]trim=start={sec(source_start)}:duration={sec(source_duration)},'
                     f'setpts=(PTS-STARTPTS)/{speed:.6f}')
            if edge_start or edge_end:
                chain += (f',tpad=start_mode=clone:start_duration={sec(edge_start)}:'
                          f'stop_mode=clone:stop_duration={sec(edge_end)}')
            if incoming:
                chain += f',format=rgba,fade=t=in:st=0:d={sec(incoming)}:alpha=1'
            if ti == 0:
                chain += f',scale={width}:{height}:force_original_aspect_ratio=decrease,setsar=1'
            scale = keyframe_expression(segment, 'scale', segment.get('scale', 1))
            if scale != '1.00000000':
                chain += f",scale=w='iw*{scale}':h='ih*{scale}':eval=frame"
            chain += ',setsar=1'
            rotation = keyframe_expression(segment, 'rotation', segment.get('rotation', 0))
            if rotation != '0.00000000':
                chain += f",rotate=angle='{rotation}*PI/180':ow='rotw(iw)':oh='roth(ih)':c=black@0"
            alpha = keyframe_expression(segment, 'opacity', segment.get('opacity', 1), 'T')
            if segment.get('mask') or alpha != '1.00000000':
                expression = mask_alpha(segment['mask']) if segment.get('mask') else '255'
                expression = f'({expression})*({alpha})'
                if incoming:
                    expression = f'({expression})*min(1,max(0,T/{sec(incoming)}))'
                chain += (f",format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                          f"a='{expression}'")
            x_value = keyframe_expression(segment, 'x', segment.get('x', 0))
            y_value = keyframe_expression(segment, 'y', segment.get('y', 0))
            x = f'(W-w)/2+({x_value})*W/2'
            y = f'(H-h)/2-({y_value})*H/2'
            chain += f',setpts=PTS-STARTPTS+{sec(effective_start)}/TB[{raw}]'
            filters.append(chain)
            filters.append(f"{current_video}[{raw}]overlay=x='{x}':y='{y}':eof_action=pass:"
                           f"shortest=0:enable='between(t,{sec(effective_start)},{sec(effective_start + effective_duration)})'[{placed}]")
            current_video = f'[{placed}]'

            if material.get('has_audio'):
                label = f'av{ti}_{si}'
                audio_source_start = int(source['start']) - round(incoming * speed)
                audio_source_duration = int(source['duration']) + round((incoming + outgoing) * speed)
                audio_edge_start = max(0, -audio_source_start) / speed
                audio_source_start = max(0, audio_source_start)
                audio_source_duration -= round(audio_edge_start * speed)
                audio = (f'[{index}:a]atrim=start={sec(audio_source_start)}:duration={sec(max(1, audio_source_duration))},'
                         f'asetpts=PTS-STARTPTS,{atempo_chain(speed)},'
                         f'{volume_filter(segment)},'
                         f'apad,atrim=duration={sec(effective_duration)},'
                         f'adelay={round((effective_start + audio_edge_start) * 1000)}:all=1[{label}]')
                filters.append(audio)
                audio_parts.append(f'[{label}]')

    for ti, track in enumerate(timeline.get('tracks', [])):
        if track.get('type') != 'audio':
            continue
        for si, segment in enumerate(track.get('segments', [])):
            material = materials[segment['material_id']]
            index = add_input(material)
            source, target = segment['source_timerange'], segment['target_timerange']
            start, duration = int(target['start']), int(target['duration'])
            label = f'aa{ti}_{si}'
            filters.append(
                f'[{index}:a]atrim=start={sec(source["start"])}:duration={sec(source["duration"])},'
                f'asetpts=PTS-STARTPTS,{atempo_chain(segment.get("speed", 1))},'
                f'{volume_filter(segment)},'
                f'apad,atrim=duration={sec(duration)},adelay={round(start / 1000)}:all=1[{label}]')
            audio_parts.append(f'[{label}]')

    text_count = 0
    text_tracks = [track for track in timeline.get('tracks', []) if track.get('type') == 'text']
    if text_tracks and not font and any(
            not materials[segment['material_id']].get('font_path')
            for track in text_tracks for segment in track.get('segments', [])):
        raise ValueError('Text rendering requires an explicitly verified --font file')
    for track in text_tracks:
        for segment in track.get('segments', []):
            material = materials[segment['material_id']]
            target = segment['target_timerange']
            start, duration = int(target['start']), int(target['duration'])
            text_file = work / 'captions' / f'{text_count:04d}.txt'
            text_file.parent.mkdir(parents=True, exist_ok=True)
            text_file.write_bytes(material['text'].encode('utf-8'))
            output = f'vtext{text_count}'
            size = text_pixels(material, width, height)
            local_time = f'(t-{sec(start)})'
            scale = keyframe_expression(segment, 'scale', 1, local_time)
            x_value = keyframe_expression(segment, 'x', segment.get('x', 0), local_time)
            y_value = keyframe_expression(segment, 'y', segment.get('y', -.78), local_time)
            alpha = keyframe_expression(segment, 'opacity', material.get('opacity', 1), local_time)
            border = max(0, round(float(material.get('border_width', .05)) * size))
            fontfile = escape_path(material.get('font_path') or font, work)
            text = escape_path(text_file, work)
            rotation = keyframe_expression(segment, 'rotation', segment.get('rotation', 0), local_time)
            enable = f"between(t,{sec(start)},{sec(start + duration)})"
            if rotation != '0.00000000':
                side = _rotated_text_canvas(width, height, segment, material)
                theta = f'(({rotation})*PI/180)'
                dx = f'({x_value})*{width / 2:.8f}'
                dy = f'-({y_value})*{height / 2:.8f}'
                text_x = f"'(w/2+cos({theta})*({dx})+sin({theta})*({dy})-text_w/2)'"
                text_y = f"'(h/2-sin({theta})*({dx})+cos({theta})*({dy})-text_h/2)'"
                filters.append(
                    f'color=c=black@0:s={side}x{side}:r={fps}:d={sec(total)},format=rgba,'
                    f"drawtext=fontfile='{fontfile}':textfile='{text}':fontsize='max(1,{size}*({scale}))':"
                    f"fontcolor={color(material.get('color'), '#FFFFFF')}:"
                    f"borderw={border}:bordercolor={color(material.get('border_color'), '#000000')}:"
                    f"alpha='{alpha}':x={text_x}:y={text_y}:enable='{enable}',"
                    f"rotate=angle='{theta}':ow={side}:oh={side}:c=black@0,"
                    f'format=rgba[textlayer{text_count}]')
                filters.append(
                    f"{current_video}[textlayer{text_count}]overlay=x=-{(side - width) // 2}:"
                    f"y=-{(side - height) // 2}:eof_action=pass:shortest=0:enable='{enable}'[{output}]")
            else:
                x = f"'(w-text_w)/2+({x_value})*w/2'"
                y = f"'(h-text_h)/2-({y_value})*h/2'"
                filters.append(
                    f"{current_video}drawtext=fontfile='{fontfile}':textfile='{text}':"
                    f"fontsize='max(1,{size}*({scale}))':"
                    f"fontcolor={color(material.get('color'), '#FFFFFF')}:"
                    f"borderw={border}:bordercolor={color(material.get('border_color'), '#000000')}:"
                    f"alpha='{alpha}':x={x}:y={y}:enable='{enable}'[{output}]")
            current_video = f'[{output}]'
            text_count += 1

    effects = [segment for track in timeline.get('tracks', []) if track.get('type') == 'effect'
               for segment in track.get('segments', []) if segment.get('name') == 'light-shake']
    if effects:
        total_range = sum(float(segment.get('params', {}).get('range', .15))
                          for segment in effects)
        max_range = min(1, total_range)
        scaled_width = f'ceil(iw*(1+{max_range * .1:.8f})/2)*2'
        scaled_height = f'ceil(ih*(1+{max_range * .1:.8f})/2)*2'
        dx = shake_expression(effects, 'x', width, height, max_range, total_range)
        dy = shake_expression(effects, 'y', width, height, max_range, total_range)
        shaken = 'vshake'
        filters.append(
            f"{current_video}scale=w='{scaled_width}':h='{scaled_height}',setsar=1,"
            f"crop={width}:{height}:x='clip((iw-ow)/2+({dx}),0,iw-ow)':"
            f"y='clip((ih-oh)/2+({dy}),0,ih-oh)',setsar=1[{shaken}]")
        current_video = f'[{shaken}]'

    audio_label = None
    if audio_parts:
        filters.append(f'anullsrc=r=48000:cl=stereo:d={sec(total)}[asilence]')
        filters.append('[asilence]' + ''.join(audio_parts) +
                       f'amix=inputs={len(audio_parts) + 1}:duration=longest:'
                       'dropout_transition=0:normalize=0,'
                       f'atrim=duration={sec(total)}[aout]')
        audio_label = '[aout]'
    # Full-range H.264 (yuvj420p) can retain the pc range flag even with
    # encoder -pix_fmt yuv420p. Convert samples as well as the range metadata;
    # merely relabelling would change contrast. Keep source media untouched.
    filters.append(f'{current_video}trim=duration={sec(total)},setpts=PTS-STARTPTS,'
                   'scale=in_range=auto:out_range=tv,format=yuv420p,setparams=range=limited[vout]')
    return inputs, ';'.join(filters), '[vout]', audio_label, warnings

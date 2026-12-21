import QtQuick

MediaPlayback {
    id:card
    compact:true
    artRect:Qt.rect(17,10,70,70)
    textRect:Qt.rect(110,14,203,44)
    titles:Component {
        Item {
            readonly property var trackData:parent?.trackData||{}
            MediaText {
                objectName:"mediaTrackTitle"
                width:parent.width;height:24;px:21;strong:true;font.letterSpacing:.4
                text:parent.trackData?.title||"Без названия"
                fontSizeMode:Text.Fit;minimumPixelSize:16;maximumLineCount:1
            }
            MediaText {
                y:24;width:parent.width;height:20;px:14
                text:parent.trackData?.artist||""
                fontSizeMode:Text.Fit;minimumPixelSize:12
            }
        }
    }
    MediaWave {
        x:108;y:55;width:207;height:27
        playback:card
    }
    Item {
        x:312;y:19;width:49;height:61
        Item {
            width:49;height:15;clip:true
            component Label: MediaText {
                width:49;height:15;px:12;font.weight:Font.DemiBold;font.letterSpacing:.1
                horizontalAlignment:Text.AlignHCenter
            }
            Label {
                objectName:"mediaPlayingLabel";text:"Играет"
                // Preserve the reference tint at 92%. Compensate for a white
                // scene behind the card at the lowest background opacity.
                color:Qt.tint(card.ink,Qt.rgba(1,1,1,.31+.32*card.unit((92-panel.preferences.mediaOpacity)/7)))
                opacity:card.smooth((card.blend-.43)/.57)
                y:card.decor?4.5*(1-card.blend):0
            }
            Label {
                objectName:"mediaPausedLabel";text:"Пауза";opacity:card.smooth((.57-card.blend)/.57)
                y:card.decor?-4.5*card.blend:0
            }
        }
        Canvas {
            x:5;y:20;width:39;height:40
            opacity:.16+card.energy*.55+.08*card.blend
            readonly property color ink:card.ink
            onInkChanged:requestPaint()
            onPaint:{
                let c=getContext("2d")
                c.reset()
                let g=c.createRadialGradient(19.5,20,0,19.5,20,19)
                g.addColorStop(0,Qt.alpha(ink,.46))
                g.addColorStop(1,Qt.alpha(ink,0))
                c.fillStyle=g
                c.fillRect(0,0,width,height)
            }
        }
        Repeater {
            model:3
            Item {
                id:bar
                required property int index
                readonly property real glyph:card.decor?card.blend:Number(card.blend>=.5)
                width:4
                height:card.mix(17,[13,19,15][index],glyph)
                       +card.energy*glyph*4.7*Math.sin(card.phase*1.34+index*1.57-.65)
                x:22.4+(index-1)*(5.6+3.3*glyph)
                y:40-height/2
                rotation:card.decor?(index-1)*glyph*7:0
                opacity:index===1?card.blend**1.45:.90+.10*card.blend
                // Cache the small rounded light. Animate the texture, not the shadow.
                Canvas {
                    x:-6;y:-6;width:16;height:30
                    transform:Scale { origin.y:6;yScale:bar.height/18 }
                    readonly property color ink:card.ink
                    onInkChanged:requestPaint()
                    onPaint:{
                        let c=getContext("2d")
                        c.reset()
                        c.beginPath()
                        c.roundedRect(6,6,4,18,2,2)
                        let g=c.createLinearGradient(0,6,0,24)
                        g.addColorStop(0,Qt.tint(ink,"#75ffffff"))
                        g.addColorStop(.53,ink)
                        g.addColorStop(1,Qt.tint(ink,"#4a0b1720"))
                        c.fillStyle=g
                        c.shadowColor=Qt.alpha(ink,.42)
                        c.shadowBlur=6
                        c.fill()
                    }
                }
            }
        }
    }
}
